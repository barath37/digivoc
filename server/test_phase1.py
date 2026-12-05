"""Phase 1 test script: sends a sample WAV to the FastAPI server and saves the TTS output WAV."""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

import httpx

from gemini_service import pcm_to_wav

DEFAULT_SERVER = "http://127.0.0.1:8000"


def main() -> None:
    parser = argparse.ArgumentParser(description="Test Phase 1 FastAPI server with a sample WAV.")
    parser.add_argument("wav_path", type=Path, help="Path to input 16 kHz 16-bit mono WAV file.")
    parser.add_argument("--server", default=DEFAULT_SERVER, help="FastAPI server base URL.")
    parser.add_argument(
        "--out",
        type=Path,
        default=Path(__file__).resolve().parent / "test_output_answer.wav",
        help="Path to save the returned TTS answer as WAV.",
    )
    args = parser.parse_args()

    if not args.wav_path.exists():
        print(f"Input WAV not found: {args.wav_path}", file=sys.stderr)
        sys.exit(1)

    wav_bytes = args.wav_path.read_bytes()
    print(f"Sending {args.wav_path} ({len(wav_bytes)} bytes) to {args.server}/ask ...")

    with httpx.Client(timeout=60.0) as client:
        t0 = time.perf_counter()
        ask_resp = client.post(
            f"{args.server}/ask",
            content=wav_bytes,
            headers={"Content-Type": "audio/wav"},
        )
        ask_ms = (time.perf_counter() - t0) * 1000
        if ask_resp.status_code != 200:
            print(f"/ask failed ({ask_resp.status_code}): {ask_resp.text}", file=sys.stderr)
            sys.exit(1)

        data = ask_resp.json()
        print(f"[/ask] HTTP {ask_resp.status_code} in {ask_ms:.0f} ms")
        print(f"  Transcript : {data['transcript']}")
        print(f"  Language   : {data['language']}")
        print(f"  Answer     : {data['answer']}")
        print(f"  Server ms  : {data['timings_ms']}")

        t1 = time.perf_counter()
        filler_resp = client.get(f"{args.server}/filler/{data['language']}")
        filler_ms = (time.perf_counter() - t1) * 1000
        if filler_resp.status_code == 200:
            print(
                f"[/filler/{data['language']}] {len(filler_resp.content)} bytes "
                f"@ {filler_resp.headers.get('X-Sample-Rate')} Hz in {filler_ms:.0f} ms"
            )
        else:
            print(f"[/filler/{data['language']}] skipped ({filler_resp.status_code})")

        t2 = time.perf_counter()
        audio_resp = client.get(f"{args.server}/audio/{data['request_id']}")
        audio_ms = (time.perf_counter() - t2) * 1000
        if audio_resp.status_code != 200:
            print(f"/audio failed ({audio_resp.status_code}): {audio_resp.text}", file=sys.stderr)
            sys.exit(1)

        sample_rate = int(audio_resp.headers.get("X-Sample-Rate", "24000"))
        pcm_bytes = audio_resp.content
        out_wav = pcm_to_wav(pcm_bytes, sample_rate=sample_rate)
        args.out.write_bytes(out_wav)

        total_ms = (time.perf_counter() - t0) * 1000
        print(
            f"[/audio/{data['request_id']}] {len(pcm_bytes)} raw PCM bytes @ {sample_rate} Hz "
            f"in {audio_ms:.0f} ms"
        )
        print(f"Total round-trip: {total_ms:.0f} ms")
        print(f"Saved answer WAV to: {args.out}")


if __name__ == "__main__":
    main()
