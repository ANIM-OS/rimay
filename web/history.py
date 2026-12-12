"""Historial de conversaciones y valoraciones de traducciones, guardados en Firestore.

Estructura:
  users/{uid}/conversations/{cid}                 título y fechas
  users/{uid}/conversations/{cid}/messages/{mid}  original o traducción (con su valoración)
  feedback/{uid}_{cid}_{mid}                      una valoración por traducción, para revisar la calidad
"""
import time
from typing import Annotated, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, StringConstraints

from web.auth import require_user
from web.db import ASCENDING, DESCENDING, db, log_event, now_iso, valid_id

router = APIRouter(prefix="/api", tags=["history"])
TITLE_CHARS = 60
BATCH_LIMIT = 400


class Feedback(BaseModel):
    conversation_id: Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_-]{1,128}$")]
    message_id: Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_-]{1,128}$")]
    rating: Optional[Literal["like", "dislike"]] = None


def conversations(uid):
    return db().collection("users").document(uid).collection("conversations")


def conversation_ref(uid, conversation_id):
    if not valid_id(conversation_id):
        raise HTTPException(404, "No se encontró esa conversación.")
    ref = conversations(uid).document(conversation_id)
    if not ref.get().exists:
        raise HTTPException(404, "No se encontró esa conversación.")
    return ref


def feedback_id(uid, conversation_id, message_id):
    return f"{uid}_{conversation_id}_{message_id}"


def save_turn(user_id, conversation_id, source_language, original, target_language, translated, *, engine=None, model=None):
    """Guarda un turno (original y traducción). Devuelve (id de conversación, id de la traducción)."""
    stamp = now_iso()
    batch = db().batch()
    if conversation_id:
        ref = conversation_ref(user_id, conversation_id)
        batch.update(ref, {"updated_at": stamp})
    else:
        ref = conversations(user_id).document()
        batch.set(ref, {"title": " ".join(original.split())[:TITLE_CHARS] or "Conversación",
                        "created_at": stamp, "updated_at": stamp})
    messages = ref.collection("messages")
    original_ref, translation_ref = messages.document(), messages.document()
    seq = time.time_ns()
    batch.set(original_ref, {"kind": "original", "language": source_language, "text": original,
                             "created_at": stamp, "seq": seq})
    batch.set(translation_ref, {"kind": "translation", "language": target_language, "text": translated,
                                "created_at": stamp, "seq": seq + 1, "source_message_id": original_ref.id,
                                "engine": engine, "model": model, "feedback": None})
    batch.commit()
    return ref.id, translation_ref.id


@router.get("/conversations")
def list_conversations(user: dict = Depends(require_user)):
    query = conversations(user["id"]).order_by("updated_at", direction=DESCENDING).limit(50)
    return [{"id": snap.id, "title": snap.get("title"), "updated_at": snap.get("updated_at")} for snap in query.stream()]


@router.get("/conversations/{conversation_id}")
def get_conversation(conversation_id: str, user: dict = Depends(require_user)):
    ref = conversation_ref(user["id"], conversation_id)
    data = ref.get().to_dict()
    messages = [
        {"id": snap.id, **{k: snap.get(k) for k in ("kind", "language", "text", "created_at")},
         "feedback": (snap.to_dict() or {}).get("feedback")}
        for snap in ref.collection("messages").order_by("seq", direction=ASCENDING).stream()
    ]
    return {"id": ref.id, "title": data.get("title"), "updated_at": data.get("updated_at"), "messages": messages}


@router.delete("/conversations/{conversation_id}", status_code=204)
def delete_conversation(conversation_id: str, user: dict = Depends(require_user)):
    ref = conversation_ref(user["id"], conversation_id)
    store = db()
    # Firestore no borra subcolecciones solo: se borran los mensajes y sus valoraciones.
    refs = []
    for snap in ref.collection("messages").stream():
        refs.append(snap.reference)
        if (snap.to_dict() or {}).get("feedback"):
            refs.append(store.collection("feedback").document(feedback_id(user["id"], conversation_id, snap.id)))
    refs.append(ref)
    for start in range(0, len(refs), BATCH_LIMIT):
        batch = store.batch()
        for item in refs[start:start + BATCH_LIMIT]:
            batch.delete(item)
        batch.commit()
    log_event("conversation_deleted", user_id=user["id"], email=user.get("email"), detail=conversation_id)


@router.post("/feedback")
def rate_translation(body: Feedback, user: dict = Depends(require_user)):
    """Registra 👍 (like) o 👎 (dislike) sobre una traducción; rating nulo retira la valoración."""
    ref = conversation_ref(user["id"], body.conversation_id)
    message_ref = ref.collection("messages").document(body.message_id)
    message = message_ref.get()
    if not message.exists:
        raise HTTPException(404, "No se encontró esa traducción.")
    data = message.to_dict()
    if data.get("kind") != "translation":
        raise HTTPException(422, "Solo se pueden valorar las traducciones.")
    store = db()
    stamp = now_iso()
    feedback_ref = store.collection("feedback").document(feedback_id(user["id"], body.conversation_id, body.message_id))
    batch = store.batch()
    batch.update(message_ref, {"feedback": body.rating, "feedback_at": stamp})
    if body.rating is None:
        batch.delete(feedback_ref)
    else:
        source = ref.collection("messages").document(data.get("source_message_id") or "-").get()
        source_data = source.to_dict() if source.exists else {}
        previous = feedback_ref.get()
        batch.set(feedback_ref, {
            "user_id": user["id"], "email": user.get("email"),
            "conversation_id": body.conversation_id, "message_id": body.message_id,
            "rating": body.rating,
            "source_language": source_data.get("language"), "source_text": source_data.get("text"),
            "target_language": data.get("language"), "translation": data.get("text"),
            "engine": data.get("engine"), "model": data.get("model"),
            "created_at": (previous.to_dict() or {}).get("created_at", stamp) if previous.exists else stamp,
            "updated_at": stamp,
        })
    batch.commit()
    log_event("feedback", user_id=user["id"], email=user.get("email"),
              detail=f"{body.rating or 'retirada'} {body.conversation_id}/{body.message_id}")
    return {"message_id": body.message_id, "rating": body.rating}
