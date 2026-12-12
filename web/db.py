"""Acceso a Firebase (Admin SDK + Firestore) y registro de eventos."""
import json
import logging
import os
import re
import sys
from datetime import datetime, timedelta, timezone

import firebase_admin
from firebase_admin import firestore

EVENT_RETENTION_DAYS = 30
DESCENDING = firestore.Query.DESCENDING
ASCENDING = firestore.Query.ASCENDING
DOC_ID = re.compile(r"^[A-Za-z0-9_-]{1,128}$")

_client = None
_LOGGER = logging.getLogger(__name__)
EVENT_LOGGER = logging.getLogger("rimay.events")
if not EVENT_LOGGER.handlers:
    # Una línea JSON por evento: Cloud Run la lee como entrada estructurada de Cloud Logging.
    _handler = logging.StreamHandler(sys.stdout)
    _handler.setFormatter(logging.Formatter("%(message)s"))
    EVENT_LOGGER.addHandler(_handler)
    EVENT_LOGGER.setLevel(logging.INFO)
    EVENT_LOGGER.propagate = False


def firebase_app():
    """Inicializa Firebase Admin una sola vez con las credenciales por defecto (ADC)."""
    try:
        return firebase_admin.get_app()
    except ValueError:
        project = os.getenv("FIREBASE_PROJECT_ID") or os.getenv("GOOGLE_CLOUD_PROJECT")
        return firebase_admin.initialize_app(options={"projectId": project} if project else None)


def db():
    global _client
    if _client is None:
        _client = firestore.client(firebase_app())
    return _client


def set_client(client):
    """Permite a las pruebas sustituir Firestore por un doble en memoria."""
    global _client
    _client = client


def now_iso():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def valid_id(value):
    return isinstance(value, str) and bool(DOC_ID.match(value))


def log_event(event, *, level="INFO", user_id=None, email=None, ip=None, path=None,
              status=None, ms=None, detail=None, persist=True):
    """Escribe el evento en stdout (Cloud Logging) y, si persist, también en Firestore.

    Nunca lanza errores y nunca recibe textos traducidos, audio ni contraseñas.
    """
    ts = now_iso()
    detail = None if detail is None else str(detail)[:500]
    fields = {"user_id": user_id, "email": email, "ip": ip, "path": path,
              "status": status, "ms": ms, "detail": detail}
    present = {key: value for key, value in fields.items() if value is not None}
    try:
        EVENT_LOGGER.log(getattr(logging, level, logging.INFO), json.dumps(
            {"severity": level, "message": event, "ts": ts, **present}, ensure_ascii=False,
        ))
    except Exception:
        _LOGGER.exception("No se pudo escribir el evento %s en stdout", event)
    if not persist:
        return
    try:
        db().collection("events").document().set({
            "ts": ts, "level": level, "event": event, **present,
            # Firestore borra el documento cuando vence este campo si se activa la política TTL.
            "expire_at": datetime.now(timezone.utc) + timedelta(days=EVENT_RETENTION_DAYS),
        })
    except Exception:
        _LOGGER.exception("No se pudo guardar el evento %s en Firestore", event)
