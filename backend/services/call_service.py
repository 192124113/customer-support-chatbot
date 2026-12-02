"""Notification calls to the support team when a ticket needs a human.

Flow for one eligible ticket
    evaluate_and_notify()  -> applies the rules, creates ONE CallNotification (idempotency key
                              "<ticket>:<escalation number>") and schedules it
    _run_notification()    -> places the call through the provider (log / twilio); on failure
                              retries up to CALL_MAX_ATTEMPTS, then falls back to a dashboard
                              notification (+ e-mail if SMTP is configured)
    handle_provider_status -> Twilio webhook / polling updates the status afterwards

Rules (all configurable in .env, none hard-coded):
  * only OPEN tickets; a resolved ticket never causes another call or retry
  * priority >= CALL_MIN_PRIORITY (a person can also escalate manually)
  * inside CALL_HOURS_START..END, except priorities listed in CALL_BYPASS_HOURS_PRIORITIES
  * never the same ticket again within CALL_MIN_INTERVAL_MINUTES
  * the unique idempotency key makes a double submit / race create one call, not two

The phone script holds no customer personal data (see call_script.py).
"""
import base64
import hashlib
import hmac
import logging
import smtplib
import threading
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, time as dtime
from email.message import EmailMessage
from typing import Optional

import httpx
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend.config import get_settings
from backend.database import crud, models
from backend.database.connection import SessionLocal
from backend.services.call_script import build_call_script, is_valid_phone, mask_phone, to_twiml
from backend.services.formatting import to_local
from backend.services.ticket_classifier import priority_rank
from backend.timeutil import utcnow

logger = logging.getLogger("support-bot.calls")

# Twilio's own sample message; allowed on trial accounts.
TRIAL_SAFE_URL = "http://demo.twilio.com/docs/voice.xml"

TERMINAL = {"COMPLETED", "CANCELLED", "DELIVERED", "SKIPPED", "FAILED"}
FAILURES = {"BUSY", "NO_ANSWER", "FAILED"}
_STATUS_MAP = {
    "queued": "INITIATED", "initiated": "INITIATED", "ringing": "INITIATED",
    "in-progress": "INITIATED", "answered": "INITIATED",
    "completed": "COMPLETED", "busy": "BUSY", "no-answer": "NO_ANSWER",
    "failed": "FAILED", "canceled": "CANCELLED", "cancelled": "CANCELLED",
}
_TICKET_CALL_STATUS = {
    "INITIATED": "CALLING", "COMPLETED": "CALL_COMPLETED", "QUEUED": "RETRY_PENDING",
    "CANCELLED": "CANCELLED",
}


# =========================================================================================
# providers
# =========================================================================================
class CallProviderError(Exception):
    pass


@dataclass
class CallResult:
    sid: str
    status: str  # raw provider status, e.g. "queued" or "completed"


class CallProvider:
    name = "base"

    def place_call(self, to: str, script: str, status_callback: Optional[str]) -> CallResult:
        raise NotImplementedError

    def fetch_status(self, sid: str) -> Optional[str]:
        return None


class LogProvider(CallProvider):
    """Free development provider: no phone call is made. The script that WOULD be spoken is
    written to the server log and to the call log, and the call counts as completed."""

    name = "log"

    def place_call(self, to: str, script: str, status_callback: Optional[str]) -> CallResult:
        logger.info("[simulated call to %s] %s", mask_phone(to), script)
        return CallResult(sid=f"LOG-{uuid.uuid4().hex[:10].upper()}", status="completed")


class TwilioProvider(CallProvider):
    """Twilio Programmable Voice over plain HTTPS (no SDK needed). Twilio trial accounts can only
    call numbers you have verified, and speak a short trial message first."""

    name = "twilio"
    BASE = "https://api.twilio.com/2010-04-01/Accounts"

    def _creds(self):
        s = get_settings()
        if not (s.twilio_account_sid and s.twilio_auth_token and s.twilio_from_number):
            raise CallProviderError("Twilio credentials are not configured")
        return s, (s.twilio_account_sid, s.twilio_auth_token)

    def _post(self, auth, data: dict) -> httpx.Response:
        try:
            return httpx.post(f"{self.BASE}/{auth[0]}/Calls.json", data=data, auth=auth, timeout=10)
        except httpx.HTTPError as exc:
            raise CallProviderError(f"Twilio unreachable: {type(exc).__name__}") from exc

    def place_call(self, to: str, script: str, status_callback: Optional[str]) -> CallResult:
        s, auth = self._creds()
        data = {"To": to, "From": s.twilio_from_number, "Twiml": to_twiml(script)}
        if status_callback:
            data["StatusCallback"] = status_callback
            data["StatusCallbackEvent"] = ["initiated", "ringing", "answered", "completed"]
        resp = self._post(auth, data)
        if resp.status_code == 400 and "trial" in resp.text.lower():
            # Trial accounts reject inline Twiml (and some other parameters). Retry with only
            # the parameters a trial allows: the phone still rings and plays Twilio's sample
            # message. The ticket details stay in the dashboard and the call log.
            logger.warning("Twilio trial limits: retrying call with the trial-safe sample message")
            resp = self._post(auth, {"To": to, "From": s.twilio_from_number, "Url": TRIAL_SAFE_URL})
        if resp.status_code >= 400:
            try:
                message = resp.json().get("message", "")
            except ValueError:
                message = ""
            raise CallProviderError(f"Twilio HTTP {resp.status_code}: {message}"[:200])
        body = resp.json()
        return CallResult(sid=body["sid"], status=body.get("status", "queued"))

    def fetch_status(self, sid: str) -> Optional[str]:
        s, auth = self._creds()
        try:
            resp = httpx.get(f"{self.BASE}/{auth[0]}/Calls/{sid}.json", auth=auth, timeout=10)
            return resp.json().get("status") if resp.status_code == 200 else None
        except (httpx.HTTPError, ValueError):
            return None


_REGISTRY = {"log": LogProvider, "twilio": TwilioProvider}
_override: Optional[CallProvider] = None


def set_provider(provider: Optional[CallProvider]) -> None:
    """Tests (or other code) can plug in a different provider."""
    global _override
    _override = provider


def get_provider() -> CallProvider:
    if _override is not None:
        return _override
    cls = _REGISTRY.get(get_settings().call_provider.strip().lower(), LogProvider)
    return cls()


# =========================================================================================
# calling hours
# =========================================================================================
def _parse_hhmm(value: str) -> dtime:
    h, m = value.strip().split(":")
    return dtime(int(h), int(m))


def in_window(start: dtime, end: dtime, now: dtime) -> bool:
    if start == end:
        return True  # no restriction
    if start < end:
        return start <= now < end
    return now >= start or now < end  # overnight window, e.g. 21:00-06:00


def within_calling_hours(now: Optional[datetime] = None) -> bool:
    s = get_settings()
    try:
        start, end = _parse_hhmm(s.call_hours_start), _parse_hhmm(s.call_hours_end)
    except (ValueError, AttributeError):
        logger.warning("Invalid CALL_HOURS_START/END; allowing calls at any time")
        return True
    return in_window(start, end, to_local(now or utcnow()).time())


# =========================================================================================
# decisions
# =========================================================================================
def _decision(called: bool, reason: str, notification: Optional[models.CallNotification] = None) -> dict:
    return {
        "called": called,
        "reason": reason,
        "notification_id": notification.id if notification else None,
        "notification_status": notification.status if notification else None,
    }


def _new_id() -> str:
    return f"CALL-{uuid.uuid4().hex[:8].upper()}"


def evaluate_and_notify(
    db: Session, ticket: models.SupportTicket, manual: bool = False, ignore_interval: bool = False
) -> dict:
    """Applies the escalation rules to one ticket and, if allowed, starts ONE notification.
    manual=True: a staff member asked for it, so the priority threshold is skipped.
    Never raises for rule failures; returns {'called', 'reason', ...}."""
    s = get_settings()

    if ticket.status != "OPEN":
        return _decision(False, "ticket_not_open")

    threshold = priority_rank(s.call_min_priority)
    if not manual and priority_rank(ticket.priority) < threshold:
        return _decision(False, "below_priority_threshold")

    event_no = (ticket.escalation_count or 0) + 1
    support_phone = (s.support_phone or "").strip()

    if not s.call_enabled or not is_valid_phone(support_phone):
        n = _dashboard_notice(db, ticket, event_no, "calls_not_configured")
        return _decision(False, "calls_not_configured", n)

    bypass = {p.strip().upper() for p in s.call_bypass_hours_priorities.split(",") if p.strip()}
    if ticket.priority.upper() not in bypass and not within_calling_hours():
        n = _dashboard_notice(db, ticket, event_no, "outside_calling_hours")
        return _decision(False, "outside_calling_hours", n)

    if (
        not ignore_interval
        and ticket.last_call_at
        and ticket.last_call_at > utcnow() - timedelta(minutes=s.call_min_interval_minutes)
    ):
        return _decision(False, "recently_called")

    key = f"{ticket.id}:{event_no}"
    existing = crud.get_notification_by_key(db, key)
    if existing:
        return _decision(False, "already_notified", existing)

    script = build_call_script(ticket.id, ticket.priority, ticket.category, ticket.order_id)
    notification = models.CallNotification(
        id=_new_id(), ticket_id=ticket.id, channel="CALL", provider=get_provider().name,
        status="QUEUED", idempotency_key=key, max_attempts=max(1, s.call_max_attempts),
        to_masked=mask_phone(support_phone), script=script,
    )
    db.add(notification)
    ticket.escalation_count = event_no
    ticket.escalated_at = utcnow()
    ticket.last_call_at = utcnow()  # set now, so a second request a moment later is blocked
    ticket.call_status = "QUEUED"
    try:
        db.commit()
    except IntegrityError:  # another request created the same event first: that one makes the call
        db.rollback()
        existing = crud.get_notification_by_key(db, key)
        return _decision(False, "already_notified", existing)

    crud.add_call_log(db, notification.id, "queued", "QUEUED", f"ticket {ticket.id}, priority {ticket.priority}")
    _schedule(notification.id, 0)
    db.refresh(notification)
    db.refresh(ticket)
    return _decision(True, "queued", notification)


def _dashboard_notice(
    db: Session, ticket: models.SupportTicket, event_no: int, reason: str
) -> models.CallNotification:
    """No call is made, but staff still see the ticket flagged in the dashboard."""
    key = f"{ticket.id}:{event_no}:dash:{reason}"
    existing = crud.get_notification_by_key(db, key)
    if existing:
        return existing
    n = models.CallNotification(
        id=_new_id(), ticket_id=ticket.id, channel="DASHBOARD", provider="dashboard",
        status="DELIVERED", idempotency_key=key, attempt_count=0, max_attempts=0,
        script=build_call_script(ticket.id, ticket.priority, ticket.category, ticket.order_id),
        last_error=reason, completed_at=utcnow(),
    )
    db.add(n)
    ticket.call_status = "SKIPPED"
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        return crud.get_notification_by_key(db, key)
    crud.add_call_log(db, n.id, "dashboard_notice", "DELIVERED", reason)
    return n


# =========================================================================================
# running a notification (background)
# =========================================================================================
def _schedule(notification_id: str, delay_seconds: float) -> None:
    if not get_settings().call_background:
        _run_notification(notification_id)  # inline: used by tests and simple setups
        return
    timer = threading.Timer(delay_seconds, _run_notification, args=(notification_id,))
    timer.daemon = True
    timer.start()


def _status_callback_url() -> Optional[str]:
    base = get_settings().public_base_url.strip().rstrip("/")
    return f"{base}/api/calls/webhook/twilio/status" if base else None


def _run_notification(notification_id: str) -> None:
    """One attempt. Uses its own database session because it may run in a background thread."""
    try:
        with SessionLocal() as db:
            n = crud.get_notification(db, notification_id)
            if n is None or n.status in TERMINAL or n.channel != "CALL":
                return
            ticket = crud.get_ticket_any(db, n.ticket_id)
            if ticket is None or ticket.status != "OPEN":
                _cancel(db, n, ticket, "ticket resolved or missing")
                return

            n.attempt_count += 1
            n.status = "INITIATED"
            n.updated_at = utcnow()
            ticket.call_status = "CALLING"
            db.commit()
            crud.add_call_log(db, n.id, "attempt", "INITIATED", f"attempt {n.attempt_count} of {n.max_attempts}")

            provider = get_provider()
            try:
                result = provider.place_call(get_settings().support_phone.strip(), n.script, _status_callback_url())
            except CallProviderError as exc:
                n.last_error = str(exc)[:250]
                crud.add_call_log(db, n.id, "provider_error", "FAILED", str(exc))
                _handle_failure(db, n, ticket)
                return
            n.provider_call_sid = result.sid
            db.commit()
            crud.add_call_log(db, n.id, "call_placed", result.status, f"provider {provider.name}, sid {result.sid}")
            _apply_status(db, n, ticket, result.status)
    except Exception:  # noqa: BLE001  (a background thread must never die silently)
        logger.exception("Notification run failed for %s", notification_id)


def _map_status(raw: str) -> str:
    return _STATUS_MAP.get((raw or "").lower(), "INITIATED")


def _apply_status(db: Session, n: models.CallNotification, ticket: models.SupportTicket, raw: str) -> None:
    internal = _map_status(raw)
    if n.status != "INITIATED":
        return  # late/duplicate provider event: the notification is finished or already retrying
    if internal in FAILURES:
        n.last_error = n.last_error or f"call {raw}"
        crud.add_call_log(db, n.id, "provider_status", internal, raw)
        _handle_failure(db, n, ticket)
        return
    n.status = internal
    n.updated_at = utcnow()
    if internal == "COMPLETED":
        n.completed_at = utcnow()
    ticket.call_status = _TICKET_CALL_STATUS.get(internal, ticket.call_status)
    db.commit()
    crud.add_call_log(db, n.id, "provider_status", internal, raw)


def _cancel(db: Session, n: models.CallNotification, ticket: Optional[models.SupportTicket], why: str) -> None:
    n.status = "CANCELLED"
    n.completed_at = utcnow()
    n.updated_at = utcnow()
    if ticket is not None and ticket.status != "OPEN":
        ticket.call_status = "CANCELLED"
    db.commit()
    crud.add_call_log(db, n.id, "cancelled", "CANCELLED", why)


def _handle_failure(db: Session, n: models.CallNotification, ticket: models.SupportTicket) -> None:
    if ticket.status != "OPEN":
        _cancel(db, n, ticket, "ticket resolved; no retry")
        return
    if n.attempt_count < n.max_attempts:
        n.status = "QUEUED"
        n.updated_at = utcnow()
        ticket.call_status = "RETRY_PENDING"
        db.commit()
        delay = get_settings().call_retry_interval_seconds
        crud.add_call_log(db, n.id, "retry_scheduled", "QUEUED", f"retrying in {delay}s")
        _schedule(n.id, delay)
        return
    _fallback(db, n, ticket)


def _fallback(db: Session, n: models.CallNotification, ticket: models.SupportTicket) -> None:
    """All attempts failed: make sure a human still finds out."""
    n.status = "FAILED"
    n.completed_at = utcnow()
    n.updated_at = utcnow()
    ticket.call_status = "FALLBACK_NOTIFIED"
    db.commit()
    crud.add_call_log(db, n.id, "all_attempts_failed", "FAILED", n.last_error)

    key = f"{n.idempotency_key}:fallback"
    if crud.get_notification_by_key(db, key) is None:
        fb = models.CallNotification(
            id=_new_id(), ticket_id=ticket.id, channel="DASHBOARD", provider="dashboard",
            status="DELIVERED", idempotency_key=key, attempt_count=0, max_attempts=0,
            script=n.script, last_error=f"call failed after {n.attempt_count} attempts",
            completed_at=utcnow(),
        )
        db.add(fb)
        try:
            db.commit()
        except IntegrityError:
            db.rollback()
            return
        crud.add_call_log(db, fb.id, "dashboard_notice", "DELIVERED", "fallback after failed call")
        if _send_email(ticket, n.script):
            crud.add_call_log(db, fb.id, "email_sent", "DELIVERED", "fallback e-mail sent")


def _send_email(ticket: models.SupportTicket, text: str) -> bool:
    s = get_settings()
    if not (s.smtp_host and s.notify_email_to):
        return False
    msg = EmailMessage()
    msg["Subject"] = f"[{ticket.priority}] Support ticket {ticket.id}"
    msg["From"] = s.smtp_from or s.smtp_user or "support-bot@localhost"
    msg["To"] = s.notify_email_to
    msg.set_content(text + "\n\nOpen the support dashboard for details.")
    try:
        with smtplib.SMTP(s.smtp_host, s.smtp_port, timeout=10) as smtp:
            smtp.starttls()
            if s.smtp_user:
                smtp.login(s.smtp_user, s.smtp_password)
            smtp.send_message(msg)
        return True
    except (OSError, smtplib.SMTPException):
        logger.exception("Fallback e-mail failed")
        return False


# =========================================================================================
# status updates, resolving, reading
# =========================================================================================
def handle_provider_status(db: Session, call_sid: str, raw_status: str) -> Optional[models.CallNotification]:
    """Twilio webhook (or polling). Unknown / stale call ids (e.g. from an earlier attempt) are ignored."""
    n = crud.get_notification_by_sid(db, call_sid)
    if n is None:
        return None
    ticket = crud.get_ticket_any(db, n.ticket_id)
    if ticket is not None:
        _apply_status(db, n, ticket, raw_status)
    return n


def refresh_status(db: Session, n: models.CallNotification) -> models.CallNotification:
    """For providers without webhooks: ask the provider where the call stands."""
    if n.channel == "CALL" and n.status == "INITIATED" and n.provider_call_sid:
        raw = get_provider().fetch_status(n.provider_call_sid)
        if raw:
            handle_provider_status(db, n.provider_call_sid, raw)
            db.refresh(n)
    return n


def cancel_open_notifications(db: Session, ticket: models.SupportTicket) -> int:
    """Called when a ticket is resolved: queued retries stop."""
    count = 0
    for n in crud.list_notifications(db, ticket.id):
        if n.channel == "CALL" and n.status in {"QUEUED", "INITIATED"}:
            _cancel(db, n, ticket, "ticket resolved")
            count += 1
    return count


def notification_dict(n: models.CallNotification, logs: Optional[list] = None) -> dict:
    d = {
        "call_id": n.id,
        "ticket_id": n.ticket_id,
        "channel": n.channel,
        "provider": n.provider,
        "status": n.status,
        "attempts": n.attempt_count,
        "max_attempts": n.max_attempts,
        "to": n.to_masked,
        "last_error": n.last_error,
        "created_at": n.created_at.isoformat(),
        "completed_at": n.completed_at.isoformat() if n.completed_at else None,
    }
    if logs is not None:
        d["logs"] = [
            {"event": lg.event, "status": lg.status, "detail": lg.detail, "at": lg.created_at.isoformat()}
            for lg in logs
        ]
    return d


# =========================================================================================
# Twilio webhook signature
# =========================================================================================
def twilio_signature(url: str, params: dict, auth_token: str) -> str:
    """Twilio's algorithm: HMAC-SHA1 over url + every POST parameter (sorted by name) as name+value."""
    data = url + "".join(f"{k}{params[k]}" for k in sorted(params))
    digest = hmac.new(auth_token.encode(), data.encode(), hashlib.sha1).digest()
    return base64.b64encode(digest).decode()


def validate_twilio_signature(url: str, params: dict, signature: str) -> bool:
    token = get_settings().twilio_auth_token
    if not token or not signature:
        return False
    return hmac.compare_digest(twilio_signature(url, params, token), signature)
