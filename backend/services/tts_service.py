"""Text-to-speech.

Provider abstraction: the chatbot only calls synthesize(); which engine makes the audio is a
setting (TTS_PROVIDER). Adding another engine (ElevenLabs, ...) means one new class plus one line
in _REGISTRY; nothing else changes.

  edge    Microsoft Edge voices via the `edge-tts` package. Free, no account, needs internet.
  openai  OpenAI /audio/speech. Paid; used only when talking to OpenAI itself.
  none    Disabled. The API then answers success=false and the web page falls back to the
          browser's built-in speech (also free, works offline).

Privacy: audio is saved under an unguessable random token, linked to one customer in the database,
deleted after AUDIO_TTL_MINUTES, and served only by an authenticated endpoint that checks the owner.
There is no public audio URL.
"""
import asyncio
import hashlib
import logging
import re
import secrets
from datetime import timedelta
from pathlib import Path
from typing import Optional

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.config import get_settings
from backend.database import models
from backend.timeutil import utcnow

logger = logging.getLogger("support-bot.tts")


class TTSError(Exception):
    """Speech could not be generated. The text reply is unaffected."""


# --- text preparation -----------------------------------------------------------------
_MD = [
    (re.compile(r"```.*?```", re.S), " "),
    (re.compile(r"!?\[([^\]]*)\]\([^)]*\)"), r"\1"),
    (re.compile(r"[*_`#>~]+"), ""),
    (re.compile(r"https?://\S+"), "link"),
]


def clean_text(text: str, max_chars: int) -> str:
    for pattern, repl in _MD:
        text = pattern.sub(repl, text or "")
    text = re.sub(r"\s+", " ", text).strip()
    if len(text) > max_chars:
        cut = text[:max_chars]
        end = max(cut.rfind(". "), cut.rfind("! "), cut.rfind("? "))
        text = cut[: end + 1] if end > max_chars // 2 else cut
    return text


# --- voices (per provider, per language) ---------------------------------------------------
DEFAULT_VOICES = {
    "edge": {"en": "en-IN-NeerjaNeural"},   # add e.g. "hi": "hi-IN-SwaraNeural" for Hindi later
    "openai": {"en": "alloy"},
}
EDGE_ALIASES = {  # so OpenAI-style names (the spec example uses "alloy") also work on Edge
    "alloy": "en-US-AriaNeural", "echo": "en-US-GuyNeural", "nova": "en-US-JennyNeural",
    "shimmer": "en-GB-SoniaNeural", "onyx": "en-US-ChristopherNeural", "fable": "en-GB-RyanNeural",
}
OPENAI_VOICES = {"alloy", "echo", "fable", "onyx", "nova", "shimmer"}
_VOICE_RE = re.compile(r"^[A-Za-z0-9_\-]{1,60}$")


def resolve_voice(provider: str, voice: Optional[str], language: str = "en") -> str:
    defaults = DEFAULT_VOICES.get(provider, {})
    default = defaults.get(language) or defaults.get("en") or get_settings().tts_default_voice
    if not voice or not _VOICE_RE.match(voice):
        return default
    if provider == "edge":
        return EDGE_ALIASES.get(voice.lower(), voice)
    if provider == "openai":
        return voice.lower() if voice.lower() in OPENAI_VOICES else default
    return default


# --- providers --------------------------------------------------------------------------------
class TTSProvider:
    name = "base"
    fmt = "mp3"

    def synthesize(self, text: str, voice: str) -> bytes:  # pragma: no cover - interface
        raise NotImplementedError


class EdgeProvider(TTSProvider):
    name = "edge"

    def synthesize(self, text: str, voice: str) -> bytes:
        try:
            import edge_tts
        except ImportError as exc:
            raise TTSError("edge-tts is not installed (pip install edge-tts)") from exc

        async def _run() -> bytes:
            audio = bytearray()
            async for chunk in edge_tts.Communicate(text, voice).stream():
                if chunk.get("type") == "audio":
                    audio.extend(chunk["data"])
            return bytes(audio)

        timeout = get_settings().tts_timeout_seconds
        try:
            data = asyncio.run(asyncio.wait_for(_run(), timeout=timeout))
        except asyncio.TimeoutError as exc:
            raise TTSError("speech service timed out") from exc
        except Exception as exc:  # noqa: BLE001  (network errors, bad voice, service changes...)
            raise TTSError(f"speech service error: {type(exc).__name__}") from exc
        if not data:
            raise TTSError("speech service returned no audio")
        return data


class OpenAIProvider(TTSProvider):
    name = "openai"

    def synthesize(self, text: str, voice: str) -> bytes:
        s = get_settings()
        if not s.openai_embeddings:  # i.e. a real OpenAI key and no third-party base URL
            raise TTSError("OpenAI TTS needs OPENAI_API_KEY for OpenAI itself")
        try:
            resp = httpx.post(
                "https://api.openai.com/v1/audio/speech",
                headers={"Authorization": f"Bearer {s.openai_api_key}"},
                json={"model": s.tts_openai_model, "input": text, "voice": voice,
                      "response_format": "mp3"},
                timeout=s.tts_timeout_seconds,
            )
        except httpx.HTTPError as exc:
            raise TTSError(f"speech service unreachable: {type(exc).__name__}") from exc
        if resp.status_code != 200:
            raise TTSError(f"speech service returned HTTP {resp.status_code}")
        return resp.content


_REGISTRY = {"edge": EdgeProvider, "openai": OpenAIProvider}
_override: Optional[TTSProvider] = None  # tests plug in a fake here


def set_provider(provider: Optional[TTSProvider]) -> None:
    global _override
    _override = provider


def get_provider() -> TTSProvider:
    if _override is not None:
        return _override
    name = get_settings().tts_provider.strip().lower()
    cls = _REGISTRY.get(name)
    if cls is None:
        raise TTSError("voice responses are turned off on this server")
    return cls()


# --- storage ------------------------------------------------------------------------------------
def _audio_dir() -> Path:
    path = Path(get_settings().audio_dir)
    path.mkdir(parents=True, exist_ok=True)
    return path


def cleanup_expired(db: Session) -> int:
    expired = list(db.scalars(select(models.AudioFile).where(models.AudioFile.expires_at < utcnow())))
    for row in expired:
        try:
            Path(row.path).unlink(missing_ok=True)
        except OSError:
            logger.warning("Could not delete expired audio file")
        db.delete(row)
    if expired:
        db.commit()
    return len(expired)


def synthesize(
    db: Session, customer_id: str, text: str, voice: Optional[str] = None, language: str = "en"
) -> dict:
    """Returns {'success', 'audio_url', 'format', 'expires_in_seconds'}. Raises TTSError on failure."""
    s = get_settings()
    cleaned = clean_text(text, s.tts_max_chars)
    if not cleaned:
        raise TTSError("there is nothing to read aloud")
    provider = get_provider()
    voice_name = resolve_voice(provider.name, voice, language)
    cleanup_expired(db)

    content_hash = hashlib.sha256(f"{provider.name}|{voice_name}|{cleaned}".encode()).hexdigest()
    ttl = timedelta(minutes=s.audio_ttl_minutes)

    cached = db.scalars(select(models.AudioFile).where(
        models.AudioFile.customer_id == customer_id,
        models.AudioFile.content_hash == content_hash,
        models.AudioFile.expires_at > utcnow(),
    )).first()
    if cached and Path(cached.path).exists():
        return _result(cached, s.audio_ttl_minutes)

    audio = provider.synthesize(cleaned, voice_name)  # may raise TTSError
    token = secrets.token_urlsafe(32)
    path = _audio_dir() / f"{token}.{provider.fmt}"
    try:
        path.write_bytes(audio)
    except OSError as exc:
        raise TTSError("could not store the audio file") from exc
    row = models.AudioFile(
        token=token, customer_id=customer_id, path=str(path), content_hash=content_hash,
        fmt=provider.fmt, expires_at=utcnow() + ttl,
    )
    db.add(row)
    db.commit()
    return _result(row, s.audio_ttl_minutes)


def _result(row: models.AudioFile, ttl_minutes: int) -> dict:
    return {
        "success": True,
        "audio_url": f"/api/voice/audio/{row.token}",
        "format": row.fmt,
        "expires_in_seconds": ttl_minutes * 60,
    }


def get_audio_for_customer(db: Session, token: str, customer_id: str) -> Optional[models.AudioFile]:
    """Owner-only, and only while not expired."""
    row = db.scalars(select(models.AudioFile).where(
        models.AudioFile.token == token,
        models.AudioFile.customer_id == customer_id,
        models.AudioFile.expires_at > utcnow(),
    )).first()
    if row is None or not Path(row.path).exists():
        return None
    return row
