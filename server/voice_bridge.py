"""Phase 5 USB Serial bridge: receives ESP32-S3 mic audio, calls Gemini LLM+TTS, and plays on Windows output."""

from __future__ import annotations

import argparse
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
import serial
import serial.tools.list_ports
import sounddevice as sd

from gemini_service import (
    DEFAULT_TTS_SAMPLE_RATE,
    TTS_MODE,
    analyze_audio,
    pcm_to_wav,
    synthesize_speech_with_fallback,
)
from local_tts import warmup_local_tts

FILLERS_DIR = Path(__file__).resolve().parent / "fillers"
MIC_SAMPLE_RATE = 16000
LEADING_SILENCE_S = 0.5


def find_esp32_port() -> str | None:
    """Auto-detect an ESP32-S3 USB CDC serial port."""
    ports = list(serial.tools.list_ports.comports())
    for p in ports:
        desc = f"{p.description} {p.manufacturer} {p.hwid}".lower()
        if any(k in desc for k in ("esp32", "espressif", "303a", "usb serial", "jtag")):
            return p.device
    return ports[0].device if len(ports) == 1 else None


def read_exact(ser: serial.Serial, n: int) -> bytes:
    """Read exactly n bytes from serial port."""
    buf = bytearray()
    while len(buf) < n:
        chunk = ser.read(n - len(buf))
        if not chunk:
            raise TimeoutError(f"Serial timeout after {len(buf)}/{n} bytes")
        buf.extend(chunk)
    return bytes(buf)


def play_pcm_with_silence(pcm_bytes: bytes, sample_rate: int = DEFAULT_TTS_SAMPLE_RATE) -> float:
    """Play raw 16-bit mono PCM on default Windows output with 0.5 s leading silence."""
    t0 = time.perf_counter()
    samples = np.frombuffer(pcm_bytes, dtype=np.int16)
    silence = np.zeros(int(LEADING_SILENCE_S * sample_rate), dtype=np.int16)
    padded = np.concatenate([silence, samples])
    sd.play(padded, samplerate=sample_rate, blocking=True)
    return (time.perf_counter() - t0) * 1000


def send_cmd(ser: serial.Serial, cmd: str) -> None:
    """Send a newline-terminated state command to the ESP32."""
    ser.write(f"{cmd}\n".encode("ascii"))
    ser.flush()


def handle_utterance(ser: serial.Serial, pcm_bytes: bytes, recv_ms: float) -> None:
    """Process one recorded utterance: Gemini STT+LLM -> filler clip -> TTS -> playback."""
    t_start = time.perf_counter()
    dur_s = len(pcm_bytes) / (MIC_SAMPLE_RATE * 2)
    print(f"\n[flow] Received {len(pcm_bytes)} bytes ({dur_s:.2f}s) in {recv_ms:.0f} ms")

    if len(pcm_bytes) < MIC_SAMPLE_RATE // 4:  # < 0.125s
        print("[flow] Audio too short -> ERROR")
        send_cmd(ser, "ERROR:TOO SHORT")
        return

    wav_bytes = pcm_to_wav(pcm_bytes, sample_rate=MIC_SAMPLE_RATE)

    # 1. STT + language + child-safe answer
    t_llm0 = time.perf_counter()
    try:
        result = analyze_audio(wav_bytes)
    except Exception as exc:
        print(f"[error] Gemini LLM failed: {exc}")
        send_cmd(ser, "ERROR:API FAIL")
        return
    llm_ms = (time.perf_counter() - t_llm0) * 1000
    print(
        f"[llm] {llm_ms:.0f} ms | lang={result.language} | "
        f"transcript={result.transcript!r} | answer={result.answer!r}"
    )

    # 2. Start TTS in background while playing pre-generated "let me think" clip
    t_tts0 = time.perf_counter()
    with ThreadPoolExecutor(max_workers=1) as pool:
        tts_future = pool.submit(synthesize_speech_with_fallback, result.answer, result.language)

        filler_path = FILLERS_DIR / f"{result.language.lower()}.pcm"
        filler_ms = 0.0
        if filler_path.exists():
            filler_ms = play_pcm_with_silence(filler_path.read_bytes(), DEFAULT_TTS_SAMPLE_RATE)
            print(f"[filler] Played {filler_path.name} (+{LEADING_SILENCE_S}s silence) in {filler_ms:.0f} ms")
        else:
            print(f"[warn] Missing filler {filler_path}; run generate_fillers.py")

        try:
            ans_pcm, ans_rate, tts_provider = tts_future.result()
        except Exception as exc:
            print(f"[error] All TTS providers failed: {exc}")
            send_cmd(ser, "ERROR:TTS FAIL")
            return
    tts_total_ms = (time.perf_counter() - t_tts0) * 1000

    # 3. Notify ESP32 -> SPEAKING, play answer, then notify -> IDLE
    try:
        send_cmd(ser, "SPEAKING")
        speak_ms = play_pcm_with_silence(ans_pcm, ans_rate)
    except Exception as exc:
        print(f"[error] Audio playback failed: {exc}")
        send_cmd(ser, "ERROR:AUDIO ERR")
        return

    send_cmd(ser, "IDLE")
    total_ms = (time.perf_counter() - t_start) * 1000
    print(
        f"[done] tts={tts_provider} recv={recv_ms:.0f}ms llm={llm_ms:.0f}ms "
        f"filler={filler_ms:.0f}ms tts+filler={tts_total_ms:.0f}ms "
        f"speak={speak_ms:.0f}ms total={total_ms:.0f}ms"
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="Digivoc Phase 5 USB Serial Voice Assistant.")
    parser.add_argument("--port", default=None, help="COM port (e.g. COM6). Auto-detected if omitted.")
    parser.add_argument("--baud", type=int, default=921600, help="Baud rate (default 921600).")
    args = parser.parse_args()

    port = args.port or find_esp32_port()
    if not port:
        avail = [f"{p.device} ({p.description})" for p in serial.tools.list_ports.comports()]
        print(f"Could not auto-detect ESP32 port. Available: {avail}", file=sys.stderr)
        print("Pass --port COMx explicitly (and close Arduino Serial Monitor first).", file=sys.stderr)
        sys.exit(1)

    for lang in ("english", "tamil", "hindi"):
        if not (FILLERS_DIR / f"{lang}.pcm").exists():
            print(f"[warn] Filler clip missing: fillers/{lang}.pcm (run generate_fillers.py)")

    if TTS_MODE != "gemini":
        warmup_local_tts()

    print(f"Digivoc Phase 5 listening on {port} @ {args.baud} baud (Ctrl+C to stop)...")
    print("Hold GPIO 10 button on ESP32-S3 to ask a question.")

    with serial.Serial(port, args.baud, timeout=2.0) as ser:
        recording = False
        pcm_buf = bytearray()
        t_rec0 = 0.0

        while True:
            raw_line = ser.readline()
            if not raw_line:
                continue
            line = raw_line.decode("utf-8", errors="replace").strip()
            if not line:
                continue

            if line == "START":
                recording = True
                pcm_buf.clear()
                t_rec0 = time.perf_counter()
                print("\n[mic] Recording...")
            elif line.startswith("DATA:") and recording:
                length = int(line.split(":", 1)[1])
                if length > 0:
                    pcm_buf.extend(read_exact(ser, length))
            elif line == "END" and recording:
                recording = False
                recv_ms = (time.perf_counter() - t_rec0) * 1000
                handle_utterance(ser, bytes(pcm_buf), recv_ms)
            else:
                print(f"[esp32] {line}")


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\nStopped.")
