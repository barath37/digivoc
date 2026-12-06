"""Local TTS provider using Facebook MMS-TTS (eng, hin, tam) via transformers + torch."""

from __future__ import annotations

import os
import threading
import time
from pathlib import Path
from typing import Any

import numpy as np

LOCAL_MODEL_DIR = Path(os.getenv("LOCAL_MODEL_DIR", r"D:\Ollama\models"))

MMS_MODEL_MAP: dict[str, str] = {
    "English": "facebook/mms-tts-eng",
    "Hindi": "facebook/mms-tts-hin",
    "Tamil": "facebook/mms-tts-tam",
}

_lock = threading.Lock()
_loaded_models: dict[str, tuple[Any, Any, str]] = {}


def _get_device() -> str:
    import torch

    return "cuda" if torch.cuda.is_available() else "cpu"


def _load_model(language: str) -> tuple[Any, Any, str]:
    """Load and cache (model, tokenizer, device) for the given language."""
    if language not in MMS_MODEL_MAP:
        raise ValueError(f"Unsupported local TTS language: {language}")

    with _lock:
        if language in _loaded_models:
            return _loaded_models[language]

        import torch
        from transformers import AutoTokenizer, VitsModel

        LOCAL_MODEL_DIR.mkdir(parents=True, exist_ok=True)
        model_id = MMS_MODEL_MAP[language]
        device = _get_device()

        t0 = time.perf_counter()
        tokenizer = AutoTokenizer.from_pretrained(model_id, cache_dir=str(LOCAL_MODEL_DIR))
        model = VitsModel.from_pretrained(model_id, cache_dir=str(LOCAL_MODEL_DIR)).to(device)
        model.eval()
        load_ms = (time.perf_counter() - t0) * 1000
        print(f"[local-tts] Loaded {model_id} on {device} (cache={LOCAL_MODEL_DIR}) in {load_ms:.0f} ms")

        _loaded_models[language] = (model, tokenizer, device)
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


def synthesize_local_speech(
    text: str,
    language: str,
    target_sample_rate: int = 24000,
) -> tuple[bytes, int, str]:
    """Generate 16-bit mono PCM at target_sample_rate using local MMS-TTS.

    Returns (pcm_bytes, sample_rate, provider_label).
    """
    import torch

    t0 = time.perf_counter()
    model, tokenizer, device = _load_model(language)

    inputs = tokenizer(text, return_tensors="pt").to(device)
    with torch.no_grad():
        waveform = model(**inputs).waveform[0].detach().cpu().float().numpy()

    src_rate = int(getattr(model.config, "sampling_rate", 16000))
    resampled = resample_pcm_float(waveform, src_rate, target_sample_rate)
    clipped = np.clip(resampled, -1.0, 1.0)
    pcm_int16 = (clipped * 32767.0).astype("<i2")

    elapsed_ms = (time.perf_counter() - t0) * 1000
    provider = f"local-mms-tts ({device}, {MMS_MODEL_MAP[language].split('/')[-1]})"
    print(f"[tts] provider={provider} bytes={pcm_int16.nbytes} time={elapsed_ms:.0f} ms")
    return pcm_int16.tobytes(), target_sample_rate, provider
