"""Local STT + language detection using faster-whisper on CUDA/CPU."""

from __future__ import annotations

import io
import os
import threading
import time
import wave
from pathlib import Path
from typing import Any, Literal

import numpy as np
from dotenv import load_dotenv

from local_tts import resample_pcm_float

SERVER_DIR = Path(__file__).resolve().parent
ROOT_DIR = SERVER_DIR.parent
load_dotenv(SERVER_DIR / ".env")
load_dotenv(ROOT_DIR / ".env")

LOCAL_MODEL_DIR = Path(os.getenv("LOCAL_MODEL_DIR", r"D:\Ollama\models"))
WHISPER_MODEL_SIZE = os.getenv("WHISPER_MODEL_SIZE", "small")

SupportedLanguage = Literal["English", "Tamil", "Hindi"]

_LANG_MAP: dict[str, SupportedLanguage] = {
    "en": "English",
    "ta": "Tamil",
    "hi": "Hindi",
}

_lock = threading.Lock()
_whisper_model: tuple[Any, str] | None = None


def _load_whisper() -> tuple[Any, str]:
    """Load and cache WhisperModel in LOCAL_MODEL_DIR."""
    global _whisper_model
    with _lock:
        if _whisper_model is not None:
            return _whisper_model

        import torch
        from faster_whisper import WhisperModel

        LOCAL_MODEL_DIR.mkdir(parents=True, exist_ok=True)
        device = "cuda" if torch.cuda.is_available() else "cpu"
        compute_type = "float16" if device == "cuda" else "int8"

        t0 = time.perf_counter()
        model = WhisperModel(
            WHISPER_MODEL_SIZE,
            device=device,
            compute_type=compute_type,
            download_root=str(LOCAL_MODEL_DIR),
        )
        load_ms = (time.perf_counter() - t0) * 1000
        print(
            f"[local-stt] Loaded faster-whisper-{WHISPER_MODEL_SIZE} on {device} "
            f"({compute_type}, cache={LOCAL_MODEL_DIR}) in {load_ms:.0f} ms"
        )
        _whisper_model = (model, device)
        return _whisper_model


def warmup_local_stt() -> None:
    """Preload faster-whisper at startup."""
    t0 = time.perf_counter()
    try:
        _load_whisper()
        print(f"[local-stt] Ready in {(time.perf_counter() - t0) * 1000:.0f} ms")
    except Exception as exc:
        print(f"[local-stt] Warmup failed ({exc}).")


def _wav_bytes_to_float16k(wav_bytes: bytes) -> np.ndarray:
    """Decode 16-bit PCM WAV bytes to mono float32 numpy array at 16 kHz."""
    with wave.open(io.BytesIO(wav_bytes), "rb") as wf:
        rate = wf.getframerate()
        channels = wf.getnchannels()
        frames = wf.readframes(wf.getnframes())
    pcm = np.frombuffer(frames, dtype="<i2").astype(np.float32) / 32768.0
    if channels > 1:
        pcm = pcm.reshape(-1, channels).mean(axis=1)
    return resample_pcm_float(pcm, rate, 16000)


def transcribe_local_audio(wav_bytes: bytes) -> tuple[str, SupportedLanguage]:
    """Transcribe WAV bytes and detect language (English, Tamil, or Hindi)."""
    t0 = time.perf_counter()
    model, device = _load_whisper()
    audio_16k = _wav_bytes_to_float16k(wav_bytes)
    segments, info = model.transcribe(audio_16k, beam_size=5)
    transcript = " ".join(seg.text.strip() for seg in segments if seg.text.strip()).strip()
    language: SupportedLanguage = _LANG_MAP.get(info.language, "English")
    elapsed_ms = (time.perf_counter() - t0) * 1000
    print(
        f"[local-stt] device={device} lang={language} (raw={info.language}, "
        f"p={info.language_probability:.2f}) time={elapsed_ms:.0f} ms | {transcript!r}"
    )
    return transcript, language
