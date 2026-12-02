"""Text-to-speech endpoints.

POST /api/voice/synthesize   -> {"success": true, "audio_url": "...", "format": "mp3"}
GET  /api/voice/audio/{token} -> the mp3, only for the customer who requested it

If speech cannot be generated, synthesize answers HTTP 200 with success=false (and
fallback="browser"), so the chat screen can keep working and use the browser's own voice.
"""
import logging

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session

from backend.api.deps import get_current_customer, voice_rate_limit
from backend.database import models
from backend.database.connection import get_db
from backend.schemas import SynthesizeRequest
from backend.services import tts_service

logger = logging.getLogger("support-bot.voice")
router = APIRouter(prefix="/api/voice", tags=["voice"])


@router.post("/synthesize")
def synthesize(
    body: SynthesizeRequest,
    customer: models.Customer = Depends(voice_rate_limit),
    db: Session = Depends(get_db),
):
    try:
        return tts_service.synthesize(db, customer.id, body.text, body.voice, body.language)
    except tts_service.TTSError as exc:
        logger.warning("TTS failed: %s", exc)
        return {"success": False, "error": str(exc), "fallback": "browser"}
    except Exception:  # noqa: BLE001
        logger.exception("Unexpected TTS failure")
        return {"success": False, "error": "voice is unavailable right now", "fallback": "browser"}


@router.get("/audio/{token}")
def audio(
    token: str,
    customer: models.Customer = Depends(get_current_customer),
    db: Session = Depends(get_db),
):
    token = token.rsplit(".", 1)[0] if token.endswith((".mp3", ".wav")) else token
    row = tts_service.get_audio_for_customer(db, token, customer.id)
    if row is None:  # also the answer for someone else's token: indistinguishable from "expired"
        raise HTTPException(status_code=404, detail={"code": "AUDIO_NOT_FOUND", "message": "Audio not found or expired."})
    return FileResponse(
        row.path, media_type="audio/mpeg",
        headers={"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"},
    )
