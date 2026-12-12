"""HTTP API and browser interface for the turn-based interpreter."""
import io
import logging
import os
from pathlib import Path
import subprocess
import time
from threading import Lock
from typing import Annotated, Literal
import wave

import numpy as np
from fastapi import BackgroundTasks, FastAPI, HTTPException, Request, Response, UploadFile, File, Depends
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, StringConstraints

from models_core import ASR_MODELS, GEMINI_DEFAULT, RATE, SPANISH_ASR, SPANISH_VOICE, TTS_MODELS, GeminiError, Models
from web.auth import client_ip, current_user, require_user, router as auth_router
from web.db import log_event
from web.history import router as history_router, save_turn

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


class TranslateRequest(Message):
    conversation_id: Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_-]{1,128}$")] | None = None


@app.middleware("http")
async def audit(request: Request, call_next):
    """Registra cada llamada a la API con su duración, estado y usuario (nunca el contenido)."""
    path = request.url.path
    if not path.startswith("/api/") or path == "/api/config":
        return await call_next(request)
    started = time.perf_counter()
    status = 500
    try:
        response = await call_next(request)
        status = response.status_code
        return response
    finally:
        user = getattr(request.state, "user", None)
        level = "ERROR" if status >= 500 else "WARNING" if status >= 400 else "INFO"
        # Solo a Cloud Logging (stdout): escribir cada solicitud en Firestore sería lento y caro.
        log_event(
            "request", level=level, user_id=user["id"] if user else None,
            email=user.get("email") if user else None, ip=client_ip(request),
            path=f"{request.method} {path}", status=status,
            ms=round((time.perf_counter() - started) * 1000), persist=False,
        )


def page(name, request):
    """Sirve una página solo a usuarios con sesión; el resto va al inicio de sesión."""
    if current_user(request) is None:
        return RedirectResponse("/login", status_code=303)
    return FileResponse(STATIC / name, headers={"Cache-Control": "no-cache"})


@app.get("/")
def index(request: Request):
    return page("index.html", request)


@app.get("/login")
def login_page(request: Request):
    if current_user(request) is not None:
        return RedirectResponse("/", status_code=303)
    return FileResponse(STATIC / "login.html", headers={"Cache-Control": "no-cache"})


@app.get("/healthz")
def health():
    return {"status": "ok"}


@app.get("/api/config")
def config():
    return {
        "engine": engine, "spanish_asr": SPANISH_ASR, "max_seconds": MAX_SECONDS,
    }


@app.get("/biblioteca")
def library(request: Request):
    return page("biblioteca.html", request)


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
async def transcribe(request: Request, language: Language, user: dict = Depends(require_user)):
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
        log_event("transcribe_error", level="ERROR", user_id=user["id"], email=user.get("email"), detail=language)
        raise HTTPException(503, "El reconocimiento no está disponible. Intenta de nuevo.") from None


@app.post("/api/translate")
def translate(message: TranslateRequest, user: dict = Depends(require_user)):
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
        log_event("translate_error", level="WARNING", user_id=user["id"], email=user.get("email"), detail=str(exc))
        raise HTTPException(503, str(exc)) from None
    except Exception:
        LOGGER.warning("Falló la traducción con %s", engine)
        log_event("translate_error", level="ERROR", user_id=user["id"], email=user.get("email"), detail=engine)
        raise HTTPException(503, "No se pudo traducir en este momento. Intenta de nuevo.") from None
    if not translated.strip():
        raise HTTPException(422, "El traductor devolvió un texto vacío.")
    target = "qu" if message.language == "es" else "es"
    try:
        conversation_id, message_id = save_turn(
            user["id"], message.conversation_id, message.language, message.text, target, translated,
            engine=engine, model=(os.getenv("GEMINI_MODEL", "").strip() or GEMINI_DEFAULT) if engine == "gemini" else None,
        )
    except HTTPException:
        raise
    except Exception:
        LOGGER.exception("No se pudo guardar el turno en el historial")
        log_event("history_error", level="ERROR", user_id=user["id"], email=user.get("email"))
        conversation_id = message_id = None
    return {"text": translated, "language": target, "conversation_id": conversation_id, "message_id": message_id}


@app.post("/api/speech")
def speech(message: Message, user: dict = Depends(require_user)):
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
        log_event("speech_error", level="ERROR", user_id=user["id"], email=user.get("email"), detail=message.language)
        raise HTTPException(503, "No se pudo generar el audio. Intenta de nuevo.") from None
    return Response(output.getvalue(), media_type="audio/wav", headers={"Cache-Control": "no-store"})


from web.documents import router as documents_router
app.include_router(auth_router)
app.include_router(history_router)
app.include_router(documents_router)
