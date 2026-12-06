"""FastAPI server for the ESP32-S3 push-to-talk voice assistant."""

from __future__ import annotations

import asyncio
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.responses import JSONResponse

from gemini_service import (
    DEFAULT_TTS_SAMPLE_RATE,
    SupportedLanguage,
    VoiceAnswer,
    analyze_audio,
    pcm_to_wav,
    synthesize_speech_with_fallback,
)

FILLERS_DIR = Path(__file__).resolve().parent / "fillers"
MIC_TEST_WAV = Path(__file__).resolve().parent / "mic_test_latest.wav"

app = FastAPI(title="Digivoc Voice Assistant Server", version="0.1.0")


@dataclass
class PendingTTS:
    """Tracks an in-flight or completed TTS job for a request."""

    task: asyncio.Task[tuple[bytes, int]]
    created_at: float


_pending_tts: dict[str, PendingTTS] = {}


def _cleanup_old_jobs(max_age_s: float = 120.0) -> None:
    now = time.monotonic()
    expired = [k for k, v in _pending_tts.items() if now - v.created_at > max_age_s]
    for k in expired:
        job = _pending_tts.pop(k, None)
        if job and not job.task.done():
            job.task.cancel()


@app.get("/health")
async def health() -> dict[str, Any]:
    """Health check endpoint."""
    fillers = {
        lang: (FILLERS_DIR / f"{lang.lower()}.pcm").exists()
        for lang in ("English", "Tamil", "Hindi")
    }
    return {"status": "ok", "fillers": fillers}


@app.post("/mic-test")
async def mic_test(request: Request) -> JSONResponse:
    """Phase 4 mic test: receive 16 kHz 16-bit mono PCM (or WAV) and save as WAV."""
    t_start = time.perf_counter()
    body = await request.body()
    if not body:
        raise HTTPException(status_code=400, detail="Empty audio body.")

    sample_rate = int(request.headers.get("x-sample-rate", "16000"))
    wav_bytes = body if body[:4] == b"RIFF" else pcm_to_wav(body, sample_rate=sample_rate)
    MIC_TEST_WAV.write_bytes(wav_bytes)

    duration_s = len(body) / (sample_rate * 2)
    elapsed_ms = (time.perf_counter() - t_start) * 1000
    print(
        f"[/mic-test] Saved {MIC_TEST_WAV.name}: {len(body)} PCM bytes "
        f"({duration_s:.2f}s @ {sample_rate} Hz) in {elapsed_ms:.0f} ms"
    )
    return JSONResponse(
        {
            "saved": str(MIC_TEST_WAV.name),
            "bytes": len(body),
            "sample_rate": sample_rate,
            "duration_s": round(duration_s, 2),
            "elapsed_ms": round(elapsed_ms, 1),
        }
    )


@app.post("/ask")
async def ask(request: Request) -> JSONResponse:
    """Accept 16 kHz 16-bit mono WAV or raw PCM, run gemini-3.5-flash-lite, and start TTS."""
    t_start = time.perf_counter()
    body = await request.body()
    if not body:
        raise HTTPException(status_code=400, detail="Empty audio body.")

    content_type = request.headers.get("content-type", "").lower()
    sample_rate = int(request.headers.get("x-sample-rate", "16000"))

    if body[:4] == b"RIFF" or "wav" in content_type:
        wav_bytes = body
    else:
        wav_bytes = pcm_to_wav(body, sample_rate=sample_rate, channels=1, sampwidth=2)

    t_decode = time.perf_counter()
    decode_ms = (t_decode - t_start) * 1000

    try:
        result: VoiceAnswer = await asyncio.to_thread(analyze_audio, wav_bytes)
    except Exception as exc:
        print(f"[error] /ask LLM failed after {((time.perf_counter() - t_start) * 1000):.0f} ms: {exc}")
        raise HTTPException(status_code=502, detail=f"Gemini LLM error: {exc}") from exc

    t_llm = time.perf_counter()
    llm_ms = (t_llm - t_decode) * 1000

    _cleanup_old_jobs()
    request_id = uuid.uuid4().hex[:12]

    async def _run_tts() -> tuple[bytes, int]:
        pcm_bytes, sample_rate, _provider = await asyncio.to_thread(
            synthesize_speech_with_fallback, result.answer, result.language
        )
        return pcm_bytes, sample_rate

    _pending_tts[request_id] = PendingTTS(
        task=asyncio.create_task(_run_tts()),
        created_at=time.monotonic(),
    )

    total_ask_ms = (time.perf_counter() - t_start) * 1000
    print(
        f"[/ask] id={request_id} bytes={len(body)} decode={decode_ms:.0f}ms "
        f"llm={llm_ms:.0f}ms total={total_ask_ms:.0f}ms lang={result.language} "
        f"transcript={result.transcript!r} answer={result.answer!r}"
    )

    return JSONResponse(
        {
            "request_id": request_id,
            "transcript": result.transcript,
            "language": result.language,
            "answer": result.answer,
            "tts_sample_rate": DEFAULT_TTS_SAMPLE_RATE,
            "timings_ms": {
                "decode": round(decode_ms, 1),
                "llm": round(llm_ms, 1),
                "total_ask": round(total_ask_ms, 1),
            },
        }
    )


@app.get("/filler/{language}")
async def get_filler(language: SupportedLanguage) -> Response:
    """Return pre-generated raw 16-bit mono PCM 'let me think' clip for the given language."""
    pcm_path = FILLERS_DIR / f"{language.lower()}.pcm"
    if not pcm_path.exists():
        raise HTTPException(
            status_code=404,
            detail=f"Filler clip for {language} not found. Run generate_fillers.py first.",
        )
    pcm_bytes = pcm_path.read_bytes()
    return Response(
        content=pcm_bytes,
        media_type="application/octet-stream",
        headers={
            "X-Sample-Rate": str(DEFAULT_TTS_SAMPLE_RATE),
            "X-Channels": "1",
            "X-Bits-Per-Sample": "16",
        },
    )


@app.get("/audio/{request_id}")
async def get_audio(request_id: str) -> Response:
    """Wait for the background TTS job and return raw 16-bit mono PCM bytes."""
    t_start = time.perf_counter()
    job = _pending_tts.pop(request_id, None)
    if job is None:
        raise HTTPException(status_code=404, detail="Unknown or expired request_id.")

    try:
        pcm_bytes, sample_rate = await job.task
    except Exception as exc:
        print(f"[error] /audio/{request_id} TTS failed: {exc}")
        raise HTTPException(status_code=502, detail=f"Gemini TTS error: {exc}") from exc

    tts_wait_ms = (time.perf_counter() - t_start) * 1000
    print(
        f"[/audio/{request_id}] pcm={len(pcm_bytes)} bytes @ {sample_rate} Hz "
        f"wait={tts_wait_ms:.0f}ms"
    )
    return Response(
        content=pcm_bytes,
        media_type="application/octet-stream",
        headers={
            "X-Sample-Rate": str(sample_rate),
            "X-Channels": "1",
            "X-Bits-Per-Sample": "16",
            "X-TTS-Wait-Ms": str(round(tts_wait_ms, 1)),
        },
    )


if __name__ == "__main__":
    import uvicorn

    uvicorn.run("main:app", host="0.0.0.0", port=8000, reload=False)
