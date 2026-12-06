"""Pre-generate 'let me think' raw PCM clips in English, Tamil, and Hindi."""

from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

from gemini_service import pcm_to_wav, synthesize_speech_with_fallback

FILLERS_DIR = Path(__file__).resolve().parent / "fillers"

FILLER_PHRASES: dict[str, str] = {
    "English": "Hmm, let me think about that!",
    "Tamil": "ம்ம், கொஞ்சம் யோசிக்கிறேன்!",
    "Hindi": "हम्म, मुझे थोड़ा सोचने दो!",
}

NAME_PHRASES: dict[str, str] = {
    "English": "My name is Jarvis!",
    "Tamil": "என் பெயர் ஜார்விஸ்!",
    "Hindi": "मेरा नाम जार्विस है!",
}


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate 'let me think' filler clips.")
    parser.add_argument(
        "--mode",
        choices=("local", "gemini", "auto"),
        default="local",
        help="TTS provider mode (default: local, so fillers match local female voice).",
    )
    args = parser.parse_args()

    FILLERS_DIR.mkdir(parents=True, exist_ok=True)
    meta: dict[str, dict[str, int | str]] = {}

    for lang, phrase in FILLER_PHRASES.items():
        t0 = time.perf_counter()
        pcm_bytes, sample_rate, provider = synthesize_speech_with_fallback(
            phrase, language=lang, tts_mode=args.mode
        )
        elapsed_ms = (time.perf_counter() - t0) * 1000

        pcm_path = FILLERS_DIR / f"{lang.lower()}.pcm"
        wav_path = FILLERS_DIR / f"{lang.lower()}.wav"
        pcm_path.write_bytes(pcm_bytes)
        wav_path.write_bytes(pcm_to_wav(pcm_bytes, sample_rate=sample_rate))

        duration_s = len(pcm_bytes) / (sample_rate * 2)
        meta[lang] = {
            "phrase": phrase,
            "provider": provider,
            "sample_rate": sample_rate,
            "bytes": len(pcm_bytes),
            "duration_ms": round(duration_s * 1000),
        }
        print(
            f"[filler] {lang} ({provider}): {len(pcm_bytes)} bytes @ {sample_rate} Hz "
            f"({duration_s:.2f}s) in {elapsed_ms:.0f} ms -> {pcm_path.name}"
        )

    for lang, phrase in NAME_PHRASES.items():
        t0 = time.perf_counter()
        pcm_bytes, sample_rate, provider = synthesize_speech_with_fallback(
            phrase, language=lang, tts_mode=args.mode
        )
        elapsed_ms = (time.perf_counter() - t0) * 1000

        pcm_path = FILLERS_DIR / f"name_{lang.lower()}.pcm"
        wav_path = FILLERS_DIR / f"name_{lang.lower()}.wav"
        pcm_path.write_bytes(pcm_bytes)
        wav_path.write_bytes(pcm_to_wav(pcm_bytes, sample_rate=sample_rate))

        duration_s = len(pcm_bytes) / (sample_rate * 2)
        meta[f"name_{lang}"] = {
            "phrase": phrase,
            "provider": provider,
            "sample_rate": sample_rate,
            "bytes": len(pcm_bytes),
            "duration_ms": round(duration_s * 1000),
        }
        print(
            f"[name] {lang} ({provider}): {len(pcm_bytes)} bytes @ {sample_rate} Hz "
            f"({duration_s:.2f}s) in {elapsed_ms:.0f} ms -> {pcm_path.name}"
        )

    meta_path = FILLERS_DIR / "metadata.json"
    meta_path.write_text(json.dumps(meta, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"Saved metadata to {meta_path}")


if __name__ == "__main__":
    main()
