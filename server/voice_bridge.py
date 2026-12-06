"""Phase 5 USB Serial bridge: receives ESP32-S3 mic audio, calls Gemini LLM+TTS, and plays on Windows output."""

from __future__ import annotations

import argparse
import re
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
import serial
import serial.tools.list_ports
import sounddevice as sd

from gemini_service import (
    DEFAULT_TTS_SAMPLE_RATE,
    STT_MODE,
    TTS_MODE,
    analyze_audio,
    pcm_to_wav,
    synthesize_speech_with_fallback,
)
from local_stt import warmup_local_stt
from local_tts import warmup_local_tts

FILLERS_DIR = Path(__file__).resolve().parent / "fillers"
MIC_SAMPLE_RATE = 16000
LEADING_SILENCE_S = 0.5
RECONNECT_DELAY_S = 1.0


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


def split_sentences(text: str, max_sentences: int = 2) -> list[str]:
    """Split answer into up to max_sentences non-empty sentences."""
    parts = [s.strip() for s in re.split(r"(?<=[.!?।])\s+", text.strip()) if s.strip()]
    if not parts:
        return [text.strip()] if text.strip() else []
    if len(parts) > max_sentences:
        parts = parts[: max_sentences - 1] + [" ".join(parts[max_sentences - 1 :])]
    return parts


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
    """Process one utterance: LLM -> filler + sentence-1 TTS -> gapless sentence-1+2 playback."""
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
        f"name_q={result.is_name_question} | "
        f"transcript={result.transcript!r} | answer={result.answer!r}"
    )

    # Fast-path when asked the assistant's name: skip "let me think" filler and go straight to SPEAKING
    if result.is_name_question:
        name_path = FILLERS_DIR / f"name_{result.language.lower()}.pcm"
        if name_path.exists():
            send_cmd(ser, "SPEAKING")
            first_audio_ms = (time.perf_counter() - t_start) * 1000
            print(f"[audio] time_to_first_audio={first_audio_ms:.0f} ms (instant name reply)")
            speak_ms = play_pcm_with_silence(name_path.read_bytes(), DEFAULT_TTS_SAMPLE_RATE)
            send_cmd(ser, "IDLE")
            total_ms = (time.perf_counter() - t_start) * 1000
            print(
                f"[done] tts=prebuilt-name recv={recv_ms:.0f}ms llm={llm_ms:.0f}ms "
                f"first_audio={first_audio_ms:.0f}ms speak={speak_ms:.0f}ms total={total_ms:.0f}ms"
            )
            return

    sentences = split_sentences(result.answer, max_sentences=2)
    if not sentences:
        send_cmd(ser, "ERROR:EMPTY ANS")
        return

    # 2. Generate sentence 1 TTS in background while playing the filler clip
    t_tts0 = time.perf_counter()
    filler_ms = 0.0
    with ThreadPoolExecutor(max_workers=2) as pool:
        s1_future = pool.submit(synthesize_speech_with_fallback, sentences[0], result.language)

        filler_path = FILLERS_DIR / f"{result.language.lower()}.pcm"
        if filler_path.exists():
            filler_ms = play_pcm_with_silence(filler_path.read_bytes(), DEFAULT_TTS_SAMPLE_RATE)
            print(
                f"[filler] Played {filler_path.name} (+{LEADING_SILENCE_S}s silence) "
                f"in {filler_ms:.0f} ms"
            )
        else:
            print(f"[warn] Missing filler {filler_path}; run generate_fillers.py")

        try:
            s1_pcm, s1_rate, tts_provider = s1_future.result()
        except Exception as exc:
            print(f"[error] All TTS providers failed on sentence 1: {exc}")
            send_cmd(ser, "ERROR:TTS FAIL")
            return

        # 3. Kick off sentence 2 TTS in background while sentence 1 starts playing immediately
        s2_future = (
            pool.submit(synthesize_speech_with_fallback, sentences[1], result.language)
            if len(sentences) > 1
            else None
        )

        try:
            send_cmd(ser, "SPEAKING")
            first_audio_ms = (time.perf_counter() - t_start) * 1000
            print(f"[audio] time_to_first_audio={first_audio_ms:.0f} ms (sentences={len(sentences)})")

            t_speak0 = time.perf_counter()
            silence = np.zeros(int(LEADING_SILENCE_S * s1_rate), dtype=np.int16)
            s1_samples = np.frombuffer(s1_pcm, dtype=np.int16)

            # Single OutputStream keeps audio continuous with no gap between sentence 1 and 2
            with sd.OutputStream(samplerate=s1_rate, channels=1, dtype="int16") as stream:
                stream.write(silence)
                stream.write(s1_samples)

                if s2_future is not None:
                    try:
                        s2_pcm, _s2_rate, tts_provider = s2_future.result()
                        s2_samples = np.frombuffer(s2_pcm, dtype=np.int16)
                        stream.write(s2_samples)
                    except Exception as exc:
                        print(f"[warn] Sentence 2 TTS failed ({exc}); played sentence 1 only.")

            speak_ms = (time.perf_counter() - t_speak0) * 1000
        except Exception as exc:
            print(f"[error] Audio playback failed: {exc}")
            send_cmd(ser, "ERROR:AUDIO ERR")
            return

    tts_total_ms = (time.perf_counter() - t_tts0) * 1000
    send_cmd(ser, "IDLE")
    total_ms = (time.perf_counter() - t_start) * 1000
    print(
        f"[done] tts={tts_provider} recv={recv_ms:.0f}ms llm={llm_ms:.0f}ms "
        f"filler={filler_ms:.0f}ms first_audio={first_audio_ms:.0f}ms "
        f"tts+filler={tts_total_ms:.0f}ms speak={speak_ms:.0f}ms total={total_ms:.0f}ms"
    )


def run_serial_session(port: str, baud: int) -> None:
    """Open serial port, sync IDLE state to OLED, and process utterances until disconnect."""
    with serial.Serial(port, baud, timeout=1.0) as ser:
        print(f"[serial] Connected to {port} @ {baud} baud -> OLED IDLE")
        send_cmd(ser, "IDLE")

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


def main() -> None:
    parser = argparse.ArgumentParser(description="Digivoc Phase 5 USB Serial Voice Assistant.")
    parser.add_argument("--port", default=None, help="COM port (e.g. COM6). Auto-detected if omitted.")
    parser.add_argument("--baud", type=int, default=921600, help="Baud rate (default 921600).")
    args = parser.parse_args()

    for lang in ("english", "tamil", "hindi"):
        if not (FILLERS_DIR / f"{lang}.pcm").exists():
            print(f"[warn] Filler clip missing: fillers/{lang}.pcm (run generate_fillers.py)")

    print("STARTING UP... Warming up local models...")
    if STT_MODE != "gemini":
        warmup_local_stt()
    if TTS_MODE != "gemini":
        warmup_local_tts()

    print("READY")
    print("Hold GPIO 10 button on ESP32-S3 to ask a question (Ctrl+C to stop).")

    while True:
        port = args.port or find_esp32_port()
        if not port:
            print(f"[serial] Waiting for ESP32-S3 COM port (retry in {RECONNECT_DELAY_S:.0f}s)...")
            time.sleep(RECONNECT_DELAY_S)
            continue

        try:
            run_serial_session(port, args.baud)
        except (serial.SerialException, OSError, TimeoutError) as exc:
            print(f"[serial] Connection lost ({exc}); retrying in {RECONNECT_DELAY_S:.0f}s...")
            time.sleep(RECONNECT_DELAY_S)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\nStopped.")
