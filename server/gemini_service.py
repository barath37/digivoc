"""Gemini API helpers for audio understanding (STT+LLM) and TTS."""

from __future__ import annotations

import io
import os
import threading
import time
import wave
from pathlib import Path
from typing import Callable, Literal, TypeVar

from dotenv import load_dotenv
from google import genai
from google.genai import types
from pydantic import BaseModel, Field

SERVER_DIR = Path(__file__).resolve().parent
ROOT_DIR = SERVER_DIR.parent
load_dotenv(SERVER_DIR / ".env")
load_dotenv(ROOT_DIR / ".env")

LLM_MODEL = "gemini-3.5-flash-lite"
TTS_MODEL = "gemini-3.8-flash-lite-tts"
DEFAULT_VOICE = "Kore"
DEFAULT_TTS_SAMPLE_RATE = 24000
STT_MODE: Literal["auto", "gemini", "local"] = os.getenv("STT_MODE", "auto").strip().lower()  # type: ignore[assignment]
TTS_MODE: Literal["auto", "gemini", "local"] = os.getenv("TTS_MODE", "auto").strip().lower()  # type: ignore[assignment]

SupportedLanguage = Literal["English", "Tamil", "Hindi"]

SYSTEM_PROMPT = (
    "You are Jarvis, a friendly, child-safe voice assistant for a 7th grade school science demo. "
    "When asked your name, always reply that your name is Jarvis "
    "(in Hindi: जार्विस, in Tamil: ஜார்விஸ்). "
    "Listen to the user's audio question. "
    "1) Transcribe what they said. "
    "2) Identify the spoken language as one of: English, Tamil, or Hindi. "
    "3) Write Hindi strictly in Devanagari script and Tamil strictly in Tamil script — never romanized. "
    "4) Give a clear, accurate, child-safe answer in that exact same language: "
    "give the direct fact first, use simple words for a 7th grader, and use at most 2 short sentences "
    "(about 25 words each). "
    "5) If the question is unclear or cannot be heard properly, politely ask the user to repeat it."
)

T = TypeVar("T")
_key_lock = threading.Lock()
_active_key_index = 0
_stt_lock = threading.Lock()
_gemini_stt_disabled = False
_tts_lock = threading.Lock()
_gemini_tts_disabled = False


class VoiceAnswer(BaseModel):
    """Structured response from gemini-3.5-flash-lite."""

    transcript: str = Field(description="Accurate transcription of the user's spoken question.")
    language: SupportedLanguage = Field(description="Spoken language: English, Tamil, or Hindi.")
    is_name_question: bool = Field(
        default=False,
        description="True only if the user is asking for the assistant's name (e.g. 'what is your name').",
    )
    answer: str = Field(
        description="Child-safe answer in the detected language, at most 2 short sentences."
    )


def get_api_keys() -> list[str]:
    """Return ordered, deduplicated Gemini API keys from env/.env or raise RuntimeError."""
    load_dotenv(SERVER_DIR / ".env", override=False)
    load_dotenv(ROOT_DIR / ".env", override=False)

    candidates: list[str] = []
    primary = os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY")
    if primary:
        candidates.extend(k.strip() for k in primary.split(","))

    multi = os.getenv("GEMINI_API_KEYS", "")
    if multi:
        candidates.extend(k.strip() for k in multi.split(","))

    keys: list[str] = []
    for key in candidates:
        if key and key != "your_gemini_api_key_here" and key not in keys:
            keys.append(key)

    if not keys:
        raise RuntimeError(
            "GEMINI_API_KEY is not configured. Copy .env.example to .env and set your key."
        )
    return keys


def _redact_keys(message: str, keys: list[str]) -> str:
    """Scrub any API key strings from error messages before logging."""
    redacted = message
    for key in keys:
        if key:
            redacted = redacted.replace(key, "[REDACTED_KEY]")
    return redacted


def _run_with_key_fallback(operation: Callable[[str], T]) -> T:
    """Run operation(api_key) with the active key, switching to the next only on failure."""
    global _active_key_index
    keys = get_api_keys()

    with _key_lock:
        start_idx = _active_key_index % len(keys)

    last_exc: Exception | None = None
    for offset in range(len(keys)):
        idx = (start_idx + offset) % len(keys)
        key = keys[idx]
        try:
            result = operation(key)
            with _key_lock:
                _active_key_index = idx
            return result
        except Exception as exc:
            last_exc = exc
            safe_err = _redact_keys(str(exc), keys)
            print(f"[warn] Gemini key #{idx + 1}/{len(keys)} failed: {safe_err}")

    assert last_exc is not None
    raise RuntimeError(_redact_keys(str(last_exc), keys)) from last_exc


def create_llm_client(api_key: str) -> genai.Client:
    """Create a Gemini client for multimodal audio + structured JSON."""
    return genai.Client(api_key=api_key)


def create_tts_client(api_key: str) -> genai.Client:
    """Create a Gemini v1beta client required for gemini-3.8-flash-lite-tts."""
    return genai.Client(
        api_key=api_key,
        http_options=types.HttpOptions(api_version="v1beta"),
    )


def pcm_to_wav(
    pcm_bytes: bytes,
    sample_rate: int = 16000,
    channels: int = 1,
    sampwidth: int = 2,
) -> bytes:
    """Wrap raw signed little-endian PCM bytes in a standard RIFF WAV header."""
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(channels)
        wf.setsampwidth(sampwidth)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm_bytes)
    return buf.getvalue()


def extract_raw_pcm(audio_bytes: bytes, default_rate: int = DEFAULT_TTS_SAMPLE_RATE) -> tuple[bytes, int]:
    """Return (raw_pcm_bytes, sample_rate) from either WAV bytes or raw L16 PCM bytes."""
    if audio_bytes[:4] == b"RIFF":
        with wave.open(io.BytesIO(audio_bytes), "rb") as wf:
            rate = wf.getframerate()
            frames = wf.readframes(wf.getnframes())
            return frames, rate
    return audio_bytes, default_rate


def _is_name_question_text(transcript: str) -> bool:
    t = transcript.lower()
    return any(
        k in t
        for k in ("your name", "who are you", "आपका नाम", "तुम्हारा नाम", "नाम क्या", "பெயர்", "பேர் என்ன")
    )


def _answer_via_gemini_text(transcript: str, language: SupportedLanguage) -> str:
    def _call(api_key: str) -> str:
        client = create_llm_client(api_key)
        response = client.models.generate_content(
            model=LLM_MODEL,
            contents=(
                f"Question ({language}): {transcript}\n"
                f"Answer in {language} (Tamil in Tamil script, Hindi in Devanagari, never romanized). "
                "Give the direct fact first in at most 2 short, simple sentences (about 25 words each) "
                "for a 7th grader. If unclear, ask to repeat it."
            ),
            config=types.GenerateContentConfig(
                system_instruction=SYSTEM_PROMPT,
                temperature=0.2,
            ),
        )
        if not response.text:
            raise RuntimeError("Empty text response from Gemini.")
        return response.text.strip()

    return _run_with_key_fallback(_call)


def _answer_via_ollama(transcript: str, language: SupportedLanguage) -> str:
    import httpx

    base_url = os.getenv("OLLAMA_URL", "http://127.0.0.1:11434").rstrip("/")
    model = os.getenv("OLLAMA_MODEL", "").strip()
    with httpx.Client(timeout=30.0) as client:
        if not model:
            tags = client.get(f"{base_url}/api/tags")
            tags.raise_for_status()
            models = [m["name"] for m in tags.json().get("models", [])]
            if not models:
                raise RuntimeError("No local Ollama models installed.")
            model = models[0]
        prompt = (
            f"You are Jarvis, a friendly, child-safe 7th grade science demo assistant. "
            f"If asked your name, say your name is Jarvis (Hindi: जार्विस, Tamil: ஜார்விஸ்). "
            f"Answer this {language} question in {language} "
            "(Hindi in Devanagari, Tamil in Tamil script, never romanized), "
            "direct fact first, at most 2 short simple sentences (about 25 words each). "
            f"If unclear, ask to repeat it.\n\nQuestion: {transcript}"
        )
        resp = client.post(
            f"{base_url}/api/generate",
            json={"model": model, "prompt": prompt, "stream": False},
        )
        resp.raise_for_status()
        text = resp.json().get("response", "").strip()
        if not text:
            raise RuntimeError("Empty response from Ollama.")
        print(f"[llm] Answered via local Ollama ({model})")
        return text


def _analyze_audio_gemini(wav_bytes: bytes) -> VoiceAnswer:
    """Run gemini-3.5-flash-lite on WAV audio and return structured transcript, language, answer."""

    def _call(api_key: str) -> VoiceAnswer:
        client = create_llm_client(api_key)
        response = client.models.generate_content(
            model=LLM_MODEL,
            contents=[
                types.Part.from_bytes(data=wav_bytes, mime_type="audio/wav"),
                "Transcribe this question, detect the language (English, Tamil, or Hindi), "
                "write Hindi in Devanagari and Tamil in Tamil script (never romanized), "
                "and answer with the direct fact first in at most 2 short, simple sentences "
                "(about 25 words each) for a 7th grader. "
                "If unclear, ask to repeat it.",
            ],
            config=types.GenerateContentConfig(
                system_instruction=SYSTEM_PROMPT,
                response_mime_type="application/json",
                response_schema=VoiceAnswer,
                temperature=0.2,
            ),
        )
        if response.parsed is None:
            raise RuntimeError(f"Model returned unparseable response: {response.text!r}")
        return response.parsed

    return _run_with_key_fallback(_call)


def analyze_audio(wav_bytes: bytes, stt_mode: str | None = None) -> VoiceAnswer:
    """Transcribe + answer using Gemini first, falling back to local faster-whisper (+ Ollama if needed)."""
    global _gemini_stt_disabled

    mode = (stt_mode or os.getenv("STT_MODE", STT_MODE)).strip().lower()
    if mode not in ("auto", "gemini", "local"):
        raise ValueError(f"Invalid STT_MODE={mode!r}; expected 'auto', 'gemini', or 'local'.")

    with _stt_lock:
        gemini_disabled = _gemini_stt_disabled

    if mode != "local" and (mode == "gemini" or not gemini_disabled):
        try:
            return _analyze_audio_gemini(wav_bytes)
        except Exception as exc:
            if mode == "gemini":
                raise
            if _is_quota_or_auth_error(exc):
                with _stt_lock:
                    _gemini_stt_disabled = True
                print("[stt] Gemini hit 429/403; falling back to local faster-whisper for rest of session.")
            else:
                print(f"[stt] Gemini audio failed ({exc}); falling back to local faster-whisper.")

    from local_stt import transcribe_local_audio

    transcript, language = transcribe_local_audio(wav_bytes)
    if not transcript:
        raise RuntimeError("Local STT heard no speech.")

    is_name = _is_name_question_text(transcript)
    try:
        if not _gemini_stt_disabled:
            answer = _answer_via_gemini_text(transcript, language)
            return VoiceAnswer(
                transcript=transcript,
                language=language,
                is_name_question=is_name,
                answer=answer,
            )
    except Exception as exc:
        print(f"[llm] Gemini text failed ({exc}); trying local Ollama.")

    answer = _answer_via_ollama(transcript, language)
    return VoiceAnswer(
        transcript=transcript,
        language=language,
        is_name_question=is_name,
        answer=answer,
    )


def _is_quota_or_auth_error(exc: Exception) -> bool:
    msg = str(exc)
    return any(tok in msg for tok in ("429", "RESOURCE_EXHAUSTED", "403", "PERMISSION_DENIED"))


def synthesize_speech_with_fallback(
    text: str,
    language: str = "English",
    tts_mode: str | None = None,
    voice_name: str = DEFAULT_VOICE,
) -> tuple[bytes, int, str]:
    """Synthesize speech according to TTS_MODE ('auto', 'gemini', or 'local').

    Returns (pcm_bytes, sample_rate, provider_name).
    """
    global _gemini_tts_disabled

    mode = (tts_mode or os.getenv("TTS_MODE", TTS_MODE)).strip().lower()
    if mode not in ("auto", "gemini", "local"):
        raise ValueError(f"Invalid TTS_MODE={mode!r}; expected 'auto', 'gemini', or 'local'.")

    if mode == "local":
        from local_tts import synthesize_local_speech

        return synthesize_local_speech(text, language, target_sample_rate=DEFAULT_TTS_SAMPLE_RATE)

    with _tts_lock:
        gemini_disabled = _gemini_tts_disabled

    if mode == "gemini" or not gemini_disabled:
        t0 = time.perf_counter()
        try:
            pcm_bytes, rate = synthesize_speech(text, voice_name=voice_name)
            elapsed_ms = (time.perf_counter() - t0) * 1000
            print(f"[tts] provider={TTS_MODEL} bytes={len(pcm_bytes)} time={elapsed_ms:.0f} ms")
            return pcm_bytes, rate, TTS_MODEL
        except Exception as exc:
            if mode == "gemini":
                raise
            if _is_quota_or_auth_error(exc):
                with _tts_lock:
                    _gemini_tts_disabled = True
                print("[tts] Gemini TTS hit 429/403; falling back to local MMS-TTS for rest of session.")
            else:
                print(f"[tts] Gemini TTS failed ({exc}); falling back to local MMS-TTS.")

    from local_tts import synthesize_local_speech

    return synthesize_local_speech(text, language, target_sample_rate=DEFAULT_TTS_SAMPLE_RATE)


def synthesize_speech(text: str, voice_name: str = DEFAULT_VOICE) -> tuple[bytes, int]:
    """Generate speech via gemini-3.8-flash-lite-tts and return (raw_pcm_bytes, sample_rate)."""

    def _call(api_key: str) -> tuple[bytes, int]:
        client = create_tts_client(api_key)
        response = client.models.generate_content(
            model=TTS_MODEL,
            contents=text,
            config=types.GenerateContentConfig(
                response_modalities=["AUDIO"],
                speech_config={
                    "voice_config": {
                        "prebuilt_voice_config": {
                            "voice_name": voice_name,
                        }
                    }
                },
            ),
        )
        candidates = response.candidates or []
        if not candidates or not candidates[0].content or not candidates[0].content.parts:
            raise RuntimeError("TTS model returned no audio candidates.")
        for part in candidates[0].content.parts:
            if part.inline_data and part.inline_data.data:
                return extract_raw_pcm(part.inline_data.data)
        raise RuntimeError("TTS response contained no inline audio data.")

    return _run_with_key_fallback(_call)


def _is_quota_or_auth_error(exc: Exception) -> bool:
    msg = str(exc)
    return any(tok in msg for tok in ("429", "RESOURCE_EXHAUSTED", "403", "PERMISSION_DENIED"))


def synthesize_speech_with_fallback(
    text: str,
    language: str = "English",
    tts_mode: str | None = None,
    voice_name: str = DEFAULT_VOICE,
) -> tuple[bytes, int, str]:
    """Synthesize speech according to TTS_MODE ('auto', 'gemini', or 'local').

    Returns (pcm_bytes, sample_rate, provider_name).
    """
    global _gemini_tts_disabled

    mode = (tts_mode or os.getenv("TTS_MODE", TTS_MODE)).strip().lower()
    if mode not in ("auto", "gemini", "local"):
        raise ValueError(f"Invalid TTS_MODE={mode!r}; expected 'auto', 'gemini', or 'local'.")

    if mode == "local":
        from local_tts import synthesize_local_speech

        return synthesize_local_speech(text, language, target_sample_rate=DEFAULT_TTS_SAMPLE_RATE)

    with _tts_lock:
        gemini_disabled = _gemini_tts_disabled

    if mode == "gemini" or not gemini_disabled:
        t0 = time.perf_counter()
        try:
            pcm_bytes, rate = synthesize_speech(text, voice_name=voice_name)
            elapsed_ms = (time.perf_counter() - t0) * 1000
            print(f"[tts] provider={TTS_MODEL} bytes={len(pcm_bytes)} time={elapsed_ms:.0f} ms")
            return pcm_bytes, rate, TTS_MODEL
        except Exception as exc:
            if mode == "gemini":
                raise
            if _is_quota_or_auth_error(exc):
                with _tts_lock:
                    _gemini_tts_disabled = True
                print("[tts] Gemini TTS hit 429/403; falling back to local MMS-TTS for rest of session.")
            else:
                print(f"[tts] Gemini TTS failed ({exc}); falling back to local MMS-TTS.")

    from local_tts import synthesize_local_speech

    return synthesize_local_speech(text, language, target_sample_rate=DEFAULT_TTS_SAMPLE_RATE)
