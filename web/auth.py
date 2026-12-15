"""Inicio de sesión con Firebase Authentication y sesiones por cookie del servidor.

El navegador inicia sesión con Firebase (correo y contraseña o Google), envía su ID token a
/api/auth/session y recibe una cookie de sesión de Firebase HttpOnly. El servidor verifica esa
cookie en cada solicitud. Cerrar sesión revoca los tokens del usuario en Firebase.
"""
import hashlib
import hmac
import logging
import os
import time
from datetime import timedelta
from typing import Annotated, Optional

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from firebase_admin import auth as fb_auth
from pydantic import BaseModel, StringConstraints

from web.db import DESCENDING, db, firebase_app, log_event, now_iso

router = APIRouter(prefix="/api", tags=["auth"])
COOKIE = "rimay_session"
SESSION_DAYS = 5
RECENT_LOGIN_SECONDS = 5 * 60
CACHE_SECONDS = 5 * 60
# Margen ante relojes desfasados unos segundos entre Google y el servidor (máximo permitido: 60).
CLOCK_SKEW_SECONDS = 10
LOGGER = logging.getLogger(__name__)
_cache = {}


class SessionRequest(BaseModel):
    id_token: Annotated[str, StringConstraints(min_length=1, max_length=4096)]
    invite_code: Optional[Annotated[str, StringConstraints(max_length=100)]] = None


# Envoltorios finos sobre Firebase Admin: las pruebas los sustituyen.
def verify_id_token(id_token):
    return fb_auth.verify_id_token(
        id_token, app=firebase_app(), check_revoked=True, clock_skew_seconds=CLOCK_SKEW_SECONDS
    )


def create_session_cookie(id_token, expires_in):
    return fb_auth.create_session_cookie(id_token, expires_in=expires_in, app=firebase_app())


def verify_session_cookie(cookie):
    return fb_auth.verify_session_cookie(
        cookie, check_revoked=True, app=firebase_app(), clock_skew_seconds=CLOCK_SKEW_SECONDS
    )


def revoke_refresh_tokens(uid):
    fb_auth.revoke_refresh_tokens(uid, app=firebase_app())


def client_ip(request):
    # Cloud Run añade la IP real al final de X-Forwarded-For; las anteriores pueden venir del cliente.
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        return forwarded.split(",")[-1].strip()[:64]
    return request.client.host if request.client else None


def admin_emails():
    return {email.strip().lower() for email in os.getenv("RIMAY_ADMINS", "").split(",") if email.strip()}


def public_user(user):
    email = (user.get("email") or "").lower()
    return {"id": user["id"], "email": user.get("email"), "name": user.get("name"),
            "admin": bool(email) and email in admin_emails()}


def _cache_key(cookie):
    return hashlib.sha256(cookie.encode()).hexdigest()


def current_user(request):
    cookie = request.cookies.get(COOKIE)
    if not cookie:
        return None
    key = _cache_key(cookie)
    cached = _cache.get(key)
    if cached and cached[0] > time.monotonic():
        return cached[1]
    try:
        claims = verify_session_cookie(cookie)
    except (fb_auth.InvalidSessionCookieError, fb_auth.UserDisabledError, ValueError):
        # Cubre cookies vencidas, revocadas o mal formadas.
        _cache.pop(key, None)
        return None
    except Exception:
        LOGGER.exception("No se pudo verificar la cookie de sesión")
        return None
    user = {"id": claims["uid"], "email": claims.get("email"), "name": claims.get("name")}
    if len(_cache) > 5000:
        _cache.clear()
    _cache[key] = (time.monotonic() + CACHE_SECONDS, user)
    return user


def require_user(request: Request):
    user = current_user(request)
    if user is None:
        raise HTTPException(401, "Inicia sesión para continuar.")
    request.state.user = user
    return user


def require_admin(user: dict = Depends(require_user)):
    if not public_user(user)["admin"]:
        raise HTTPException(403, "Solo los administradores pueden ver esta información.")
    return user


@router.get("/auth/config")
def auth_config():
    """Configuración pública del SDK web de Firebase (la apiKey web no es un secreto)."""
    project = os.getenv("FIREBASE_PROJECT_ID") or os.getenv("GOOGLE_CLOUD_PROJECT") or ""
    config = {
        "apiKey": os.getenv("FIREBASE_API_KEY", ""),
        "authDomain": os.getenv("FIREBASE_AUTH_DOMAIN") or (f"{project}.firebaseapp.com" if project else ""),
        "projectId": project,
        "appId": os.getenv("FIREBASE_APP_ID", ""),
    }
    emulator = os.getenv("FIREBASE_AUTH_EMULATOR_HOST", "")
    return {
        "configured": bool(config["apiKey"] and config["projectId"]),
        "firebase": config,
        "invite_required": bool(os.getenv("RIMAY_INVITE_CODE", "").strip()),
        "emulator": f"http://{emulator}" if emulator else None,
    }


@router.post("/auth/session")
def create_session(body: SessionRequest, request: Request, response: Response):
    ip = client_ip(request)
    try:
        claims = verify_id_token(body.id_token)
    except Exception as error:
        # Solo el tipo y un mensaje corto del error: nunca el token.
        reason = f"{type(error).__name__}: {str(error)[:200]}"
        log_event("session_rejected", level="WARNING", ip=ip, detail=f"token inválido ({reason})")
        raise HTTPException(401, "No se pudo verificar el inicio de sesión. Inténtalo de nuevo.") from None
    if time.time() - claims.get("auth_time", 0) > RECENT_LOGIN_SECONDS:
        raise HTTPException(401, "El inicio de sesión es demasiado antiguo. Vuelve a entrar.")
    uid, email = claims["uid"], claims.get("email")
    profile_ref = db().collection("users").document(uid)
    profile = profile_ref.get()
    approved = profile.exists and (profile.to_dict() or {}).get("approved", False)
    invite = os.getenv("RIMAY_INVITE_CODE", "").strip()
    if invite and not approved:
        if not hmac.compare_digest((body.invite_code or "").strip().encode(), invite.encode()):
            log_event("session_rejected", level="WARNING", user_id=uid, email=email, ip=ip, detail="código de invitación")
            raise HTTPException(403, "Esta cuenta necesita un código de invitación válido la primera vez que entra.")
    stamp = now_iso()
    data = {"email": email, "name": claims.get("name"), "approved": True, "last_login": stamp,
            "provider": (claims.get("firebase") or {}).get("sign_in_provider")}
    if not profile.exists:
        data["created_at"] = stamp
    profile_ref.set(data, merge=True)
    try:
        cookie = create_session_cookie(body.id_token, timedelta(days=SESSION_DAYS))
    except Exception:
        LOGGER.exception("Firebase no creó la cookie de sesión")
        raise HTTPException(503, "No se pudo iniciar la sesión en este momento.") from None
    secure = request.headers.get("x-forwarded-proto", request.url.scheme) == "https"
    response.set_cookie(COOKIE, cookie, max_age=SESSION_DAYS * 86400, httponly=True,
                        samesite="lax", secure=secure, path="/")
    log_event("login", user_id=uid, email=email, ip=ip, detail=data["provider"])
    return {"user": public_user({"id": uid, "email": email, "name": claims.get("name")})}


@router.post("/auth/logout", status_code=204)
def logout(request: Request, response: Response):
    user = current_user(request)
    cookie = request.cookies.get(COOKIE)
    if cookie:
        _cache.pop(_cache_key(cookie), None)
    if user:
        try:
            # Invalida esta y cualquier otra sesión abierta del usuario.
            revoke_refresh_tokens(user["id"])
        except Exception:
            LOGGER.exception("No se pudieron revocar los tokens de %s", user["id"])
        log_event("logout", user_id=user["id"], email=user.get("email"), ip=client_ip(request))
    response.delete_cookie(COOKIE, path="/")


@router.get("/auth/me")
def me(request: Request):
    user = current_user(request)
    return {"user": public_user(user) if user else None}


@router.get("/admin/logs")
def logs(limit: int = 100, event: Optional[str] = None, level: Optional[str] = None,
         admin: dict = Depends(require_admin)):
    limit = max(1, min(limit, 500))
    # Se filtra en Python para no exigir índices compuestos en Firestore.
    query = db().collection("events").order_by("ts", direction=DESCENDING).limit(limit if not (event or level) else 1000)
    rows = []
    for snapshot in query.stream():
        row = snapshot.to_dict()
        if event and row.get("event") != event:
            continue
        if level and row.get("level") != level.upper():
            continue
        row.pop("expire_at", None)
        rows.append({"id": snapshot.id, **row})
        if len(rows) >= limit:
            break
    return rows


@router.get("/admin/feedback")
def feedback_report(limit: int = 100, rating: Optional[str] = None, admin: dict = Depends(require_admin)):
    """Valoraciones de traducciones, para revisar la calidad con hablantes."""
    limit = max(1, min(limit, 500))
    query = db().collection("feedback").order_by("updated_at", direction=DESCENDING).limit(limit if not rating else 1000)
    rows = []
    for snapshot in query.stream():
        row = snapshot.to_dict()
        if rating and row.get("rating") != rating:
            continue
        rows.append({"id": snapshot.id, **row})
        if len(rows) >= limit:
            break
    return rows
