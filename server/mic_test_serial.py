"""Phase 4 USB Serial mic test receiver: saves ESP32-S3 INMP441 audio to mic_test_latest.wav."""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

import serial
import serial.tools.list_ports

from gemini_service import pcm_to_wav

OUT_WAV = Path(__file__).resolve().parent / "mic_test_latest.wav"
SAMPLE_RATE = 16000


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


def main() -> None:
    parser = argparse.ArgumentParser(description="Receive Phase 4 mic audio over USB Serial.")
    parser.add_argument("--port", default=None, help="COM port (e.g. COM6). Auto-detected if omitted.")
    parser.add_argument("--baud", type=int, default=921600, help="Baud rate (default 921600).")
    args = parser.parse_args()

    port = args.port or find_esp32_port()
    if not port:
        avail = [f"{p.device} ({p.description})" for p in serial.tools.list_ports.comports()]
        print(f"Could not auto-detect ESP32 port. Available: {avail}", file=sys.stderr)
        print("Pass --port COMx explicitly (and close Arduino Serial Monitor first).", file=sys.stderr)
        sys.exit(1)

    print(f"Listening on {port} @ {args.baud} baud (Ctrl+C to stop)...")
    print("Hold GPIO 10 button on ESP32-S3 to record...")

    with serial.Serial(port, args.baud, timeout=2.0) as ser:
        recording = False
        pcm_buf = bytearray()
        t_start = 0.0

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
                t_start = time.perf_counter()
                print("\n[rec] Recording started...")
            elif line.startswith("DATA:") and recording:
                length = int(line.split(":", 1)[1])
                if length > 0:
                    pcm_buf.extend(read_exact(ser, length))
            elif line == "END" and recording:
                recording = False
                elapsed_ms = (time.perf_counter() - t_start) * 1000
                dur_s = len(pcm_buf) / (SAMPLE_RATE * 2)
                wav_bytes = pcm_to_wav(bytes(pcm_buf), sample_rate=SAMPLE_RATE)
                OUT_WAV.write_bytes(wav_bytes)
                print(
                    f"[rec] Saved {OUT_WAV.name}: {len(pcm_buf)} PCM bytes "
                    f"({dur_s:.2f}s @ {SAMPLE_RATE} Hz) in {elapsed_ms:.0f} ms"
                )
                ser.write(f"SAVED:{dur_s:.1f}\n".encode("ascii"))
                ser.flush()
            else:
                print(f"[esp32] {line}")


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\nStopped.")
