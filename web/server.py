"""HTTP API and browser interface for the turn-based interpreter."""
import io
import logging
import os
from pathlib import Path
import subprocess
from threading import Lock
from typing import Annotated, Literal
import wave

import numpy as np
from fastapi import BackgroundTasks, FastAPI, HTTPException, Request, Response, UploadFile, File, Depends
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, StringConstraints

from models_core import ASR_MODELS, RATE, SPANISH_ASR, SPANISH_VOICE, TTS_MODELS, GeminiError, Models

Language = Literal["es", "qu"]
MAX_AUDIO_BYTES = 2 * 1024 * 1024
MAX_SECONDS = 20
STATIC = Path(__file__).with_name("static")
LOGGER = logging.getLogger(__name__)

app = FastAPI(title="Rimay", docs_url=None, redoc_url=None, openapi_url=None)
app.mount("/static", StaticFiles(directory=STATIC), name="static")
models = Models()
model_lock = Lock()
engine = os.getenv("TRANSLATION_ENGINE", "gemini")
if engine not in {"nllb", "gemini"}:
    raise ValueError("TRANSLATION_ENGINE debe ser nllb o gemini.")


class Message(BaseModel):
    language: Language
    text: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)]


@app.get("/")
def index():
    return FileResponse(STATIC / "index.html", headers={"Cache-Control": "no-cache"})


@app.get("/healthz")
def health():
    return {"status": "ok"}


@app.get("/api/config")
def config():
    return {
        "engine": engine, "spanish_asr": SPANISH_ASR, "max_seconds": MAX_SECONDS,
    }


@app.get("/biblioteca")
def library():
    return FileResponse(STATIC / "biblioteca.html", headers={"Cache-Control": "no-cache"})


def decode_audio(data):
    try:
        decoded = subprocess.run(
            ["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error",
             "-protocol_whitelist", "pipe", "-format_whitelist", "matroska,webm,mov,mp4,m4a,3gp,3g2,mj2,ogg,wav",
             "-i", "pipe:0", "-map", "0:a:0", "-t", str(MAX_SECONDS + 1),
             "-ac", "1", "-ar", str(RATE), "-f", "f32le", "pipe:1"],
            input=data, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            timeout=8, check=True,
        )
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired):
        raise HTTPException(422, "No se pudo leer la grabación.") from None
    audio = np.frombuffer(decoded.stdout, dtype="<f4")
    if len(audio) > RATE * MAX_SECONDS:
        raise HTTPException(422, f"Graba como máximo {MAX_SECONDS} segundos.")
    if len(audio) < RATE // 5:
        raise HTTPException(422, "La grabación es demasiado corta.")
    return audio.copy()


def recognize(data, language):
    audio = decode_audio(data)
    # Measure the strongest 20 ms window so pauses do not hide a quiet voice.
    window = RATE // 50
    frames = audio[:len(audio) // window * window].reshape(-1, window)
    level = float(np.sqrt(np.max(np.mean(frames * frames, axis=1))))
    if not np.isfinite(level):
        raise HTTPException(422, "La grabación no contiene audio válido.")
    if level < 0.0002:
        raise HTTPException(422, "La grabación llegó casi en silencio. Comprueba la entrada y el nivel del micrófono.")
    if level < 0.06:
        gain = min(0.06 / level, 8.0)
        audio = np.clip(audio * gain, -1.0, 1.0)
    with model_lock:
        original = models.transcribe(audio, language, next(iter(ASR_MODELS.values())), retry_quiet_voice=True)
    if not original:
        name = "español" if language == "es" else "quechua"
        raise HTTPException(422, f"Llegó audio, pero no se reconocieron palabras en {name}. Graba una frase corta y clara.")
    return {"text": original, "language": language}


@app.post("/api/transcribe")
async def transcribe(request: Request, language: Language):
    data = bytearray()
    async for chunk in request.stream():
        if len(data) + len(chunk) > MAX_AUDIO_BYTES:
            raise HTTPException(413, "La grabación supera el tamaño permitido.")
        data.extend(chunk)
    try:
        return await run_in_threadpool(recognize, data, language)
    except HTTPException:
        raise
    except Exception:
        LOGGER.exception("Falló el reconocimiento de %s", language)
        raise HTTPException(503, "El reconocimiento no está disponible. Intenta de nuevo.") from None


@app.post("/api/translate")
def translate(message: Message):
    if engine == "gemini" and not os.getenv("GEMINI_API_KEY", "").strip():
        raise HTTPException(503, "Gemini requiere configurar GEMINI_API_KEY en el servidor.")
    try:
        if engine == "gemini":
            translated = models.translate(message.text, message.language, engine)
        else:
            with model_lock:
                translated = models.translate(message.text, message.language, engine)
    except GeminiError as exc:
        LOGGER.warning("Falló la traducción con Gemini: %s", exc)
        raise HTTPException(503, str(exc)) from None
    except Exception:
        LOGGER.warning("Falló la traducción con %s", engine)
        raise HTTPException(503, "No se pudo traducir en este momento. Intenta de nuevo.") from None
    if not translated.strip():
        raise HTTPException(422, "El traductor devolvió un texto vacío.")
    return {"text": translated, "language": "qu" if message.language == "es" else "es"}


@app.post("/api/speech")
def speech(message: Message):
    voice = SPANISH_VOICE if message.language == "es" else TTS_MODELS["Ayacucho (quy)"]
    try:
        with model_lock:
            samples, rate = models.synthesize(message.text, voice)
        pcm = (np.clip(np.atleast_1d(samples), -1, 1) * 32767).astype("<i2")
        output = io.BytesIO()
        with wave.open(output, "wb") as wav:
            wav.setparams((1, 2, rate, 0, "NONE", "not compressed"))
            wav.writeframes(pcm.tobytes())
    except Exception:
        LOGGER.exception("Falló la síntesis de %s", message.language)
        raise HTTPException(503, "No se pudo generar el audio. Intenta de nuevo.") from None
    return Response(output.getvalue(), media_type="audio/wav", headers={"Cache-Control": "no-store"})


from web.documents import router as documents_router
app.include_router(documents_router)
