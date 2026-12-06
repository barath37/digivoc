"""Local female-voice TTS provider using ai4bharat/indic-parler-tts (fp16+SDPA on CUDA) with MMS-TTS backup."""

from __future__ import annotations

import os
import threading
import time
from pathlib import Path
from typing import Any

import numpy as np
from dotenv import load_dotenv

SERVER_DIR = Path(__file__).resolve().parent
ROOT_DIR = SERVER_DIR.parent
load_dotenv(SERVER_DIR / ".env")
load_dotenv(ROOT_DIR / ".env")

LOCAL_MODEL_DIR = Path(os.getenv("LOCAL_MODEL_DIR", r"D:\Ollama\models"))
INDIC_PARLER_MODEL_ID = "ai4bharat/indic-parler-tts"

SPEAKER_NAMES: dict[str, str] = {
    "English": "Mary",
    "Hindi": "Divya",
    "Tamil": "Jaya",
}

MMS_MODEL_MAP: dict[str, str] = {
    "English": "facebook/mms-tts-eng",
    "Hindi": "facebook/mms-tts-hin",
    "Tamil": "facebook/mms-tts-tam",
}

_lock = threading.Lock()
_parler_cache: tuple[Any, Any, Any, str, Any] | None = None
_mms_cache: dict[str, tuple[Any, Any, str]] = {}


def _voice_description(language: str) -> str:
    speaker = SPEAKER_NAMES.get(language, "Mary")
    return (
        f"{speaker} speaks clearly at a moderate pace in a close-sounding recording "
        "with very clear audio and no background noise. Female speaker."
    )


def _get_hf_token() -> str | None:
    load_dotenv(SERVER_DIR / ".env", override=False)
    load_dotenv(ROOT_DIR / ".env", override=False)
    token = os.getenv("HF_TOKEN", "").strip()
    return token or None


def _load_parler() -> tuple[Any, Any, Any, str, Any]:
    """Load and cache Indic Parler-TTS (fp16 + SDPA on CUDA when available)."""
    global _parler_cache
    with _lock:
        if _parler_cache is not None:
            return _parler_cache

        import torch
        from parler_tts import ParlerTTSForConditionalGeneration
        from transformers import AutoTokenizer

        LOCAL_MODEL_DIR.mkdir(parents=True, exist_ok=True)
        hf_token = _get_hf_token()
        device = "cuda:0" if torch.cuda.is_available() else "cpu"
        dtype = torch.float16 if device.startswith("cuda") else torch.float32

        t0 = time.perf_counter()
        load_kwargs: dict[str, Any] = {
            "cache_dir": str(LOCAL_MODEL_DIR),
            "torch_dtype": dtype,
        }
        if hf_token:
            load_kwargs["token"] = hf_token

        attn_mode = "default"
        try:
            try:
                model = ParlerTTSForConditionalGeneration.from_pretrained(
                    INDIC_PARLER_MODEL_ID,
                    attn_implementation="sdpa",
                    **load_kwargs,
                ).to(device)
                attn_mode = "sdpa"
            except (TypeError, ValueError):
                torch.set_default_dtype(torch.float32)
                model = ParlerTTSForConditionalGeneration.from_pretrained(
                    INDIC_PARLER_MODEL_ID,
                    **load_kwargs,
                ).to(device)
        finally:
            torch.set_default_dtype(torch.float32)

        model.eval()

        tok_kwargs: dict[str, Any] = {"cache_dir": str(LOCAL_MODEL_DIR)}
        if hf_token:
            tok_kwargs["token"] = hf_token

        prompt_tokenizer = AutoTokenizer.from_pretrained(INDIC_PARLER_MODEL_ID, **tok_kwargs)
        desc_tokenizer = AutoTokenizer.from_pretrained(
            model.config.text_encoder._name_or_path, **tok_kwargs
        )
        load_ms = (time.perf_counter() - t0) * 1000
        print(
            f"[local-tts] Loaded {INDIC_PARLER_MODEL_ID} on {device} "
            f"(dtype={dtype}, attn={attn_mode}, cache={LOCAL_MODEL_DIR}) in {load_ms:.0f} ms"
        )
        _parler_cache = (model, prompt_tokenizer, desc_tokenizer, device, dtype)
        return _parler_cache


def _load_mms(language: str) -> tuple[Any, Any, str]:
    """Load and cache backup MMS-TTS model for the given language."""
    if language not in MMS_MODEL_MAP:
        raise ValueError(f"Unsupported local TTS language: {language}")

    with _lock:
        if language in _mms_cache:
            return _mms_cache[language]

        import torch
        from transformers import AutoTokenizer, VitsModel

        LOCAL_MODEL_DIR.mkdir(parents=True, exist_ok=True)
        model_id = MMS_MODEL_MAP[language]
        device = "cuda:0" if torch.cuda.is_available() else "cpu"

        t0 = time.perf_counter()
        tokenizer = AutoTokenizer.from_pretrained(model_id, cache_dir=str(LOCAL_MODEL_DIR))
        model = VitsModel.from_pretrained(
            model_id, cache_dir=str(LOCAL_MODEL_DIR), torch_dtype=torch.float32
        ).to(device)
        model.eval()
        load_ms = (time.perf_counter() - t0) * 1000
        print(f"[local-tts] Loaded backup {model_id} on {device} in {load_ms:.0f} ms")

        _mms_cache[language] = (model, tokenizer, device)
        return model, tokenizer, device


def resample_pcm_float(audio: np.ndarray, src_rate: int, dst_rate: int) -> np.ndarray:
    """Resample 1D float32 audio array from src_rate to dst_rate via linear interpolation."""
    if src_rate == dst_rate or len(audio) == 0:
        return audio
    duration = len(audio) / float(src_rate)
    dst_len = max(1, int(round(duration * dst_rate)))
    src_x = np.linspace(0.0, duration, num=len(audio), endpoint=False)
    dst_x = np.linspace(0.0, duration, num=dst_len, endpoint=False)
    return np.interp(dst_x, src_x, audio).astype(np.float32)


def _to_pcm16_bytes(waveform: np.ndarray, src_rate: int, target_sample_rate: int) -> bytes:
    resampled = resample_pcm_float(waveform, src_rate, target_sample_rate)
    # Normalize loudness so Tamil/Hindi match English volume without amplifying silence
    peak = float(np.max(np.abs(resampled))) if len(resampled) > 0 else 0.0
    if peak > 1e-4:
        gain = min(0.85 / peak, 6.0)
        resampled = resampled * gain
    clipped = np.clip(resampled, -1.0, 1.0)
    return (clipped * 32767.0).astype("<i2").tobytes()


def _synthesize_parler(text: str, language: str, target_sample_rate: int) -> tuple[bytes, int, str]:
    import torch

    t0 = time.perf_counter()
    model, prompt_tokenizer, desc_tokenizer, device, _dtype = _load_parler()

    desc = _voice_description(language)
    desc_inputs = desc_tokenizer(desc, return_tensors="pt").to(device)
    prompt_inputs = prompt_tokenizer(text, return_tensors="pt").to(device)

    with torch.no_grad():
        generation = model.generate(
            input_ids=desc_inputs.input_ids,
            attention_mask=desc_inputs.attention_mask,
            prompt_input_ids=prompt_inputs.input_ids,
            prompt_attention_mask=prompt_inputs.attention_mask,
        )

    waveform = generation.detach().cpu().float().numpy().squeeze()
    src_rate = int(getattr(model.config, "sampling_rate", 44100))
    pcm_bytes = _to_pcm16_bytes(waveform, src_rate, target_sample_rate)

    elapsed_ms = (time.perf_counter() - t0) * 1000
    speaker = SPEAKER_NAMES.get(language, "Mary")
    provider = f"indic-parler-tts ({speaker}, {device})"
    print(f"[tts] provider={provider} bytes={len(pcm_bytes)} time={elapsed_ms:.0f} ms")
    return pcm_bytes, target_sample_rate, provider


def _synthesize_mms(text: str, language: str, target_sample_rate: int) -> tuple[bytes, int, str]:
    import torch

    t0 = time.perf_counter()
    model, tokenizer, device = _load_mms(language)

    inputs = tokenizer(text, return_tensors="pt").to(device)
    with torch.no_grad():
        waveform = model(**inputs).waveform[0].detach().cpu().float().numpy()

    src_rate = int(getattr(model.config, "sampling_rate", 16000))
    pcm_bytes = _to_pcm16_bytes(waveform, src_rate, target_sample_rate)

    elapsed_ms = (time.perf_counter() - t0) * 1000
    provider = f"backup-mms-tts ({device}, {MMS_MODEL_MAP[language].split('/')[-1]})"
    print(f"[tts] provider={provider} bytes={len(pcm_bytes)} time={elapsed_ms:.0f} ms")
    return pcm_bytes, target_sample_rate, provider


def warmup_local_tts() -> None:
    """Load Indic Parler-TTS once at startup and run a short warmup pass."""
    t0 = time.perf_counter()
    try:
        _synthesize_parler("Ready.", "English", target_sample_rate=24000)
        print(f"[local-tts] Warmup complete in {(time.perf_counter() - t0) * 1000:.0f} ms")
    except Exception as exc:
        print(f"[local-tts] Warmup failed ({exc}); will use MMS-TTS backup if needed.")


def synthesize_local_speech(
    text: str,
    language: str,
    target_sample_rate: int = 24000,
) -> tuple[bytes, int, str]:
    """Generate 16-bit mono PCM using Indic Parler-TTS, falling back to MMS-TTS on error."""
    try:
        return _synthesize_parler(text, language, target_sample_rate)
    except Exception as exc:
        print(f"[local-tts] Indic Parler-TTS failed ({exc}); using MMS-TTS backup.")
        return _synthesize_mms(text, language, target_sample_rate)
