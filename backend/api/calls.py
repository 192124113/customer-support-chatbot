"""Call notification endpoints (staff only) and the Twilio status webhook."""
import logging
from typing import Optional
from urllib.parse import parse_qsl

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.orm import Session

from backend.api.deps import Principal, require_staff
from backend.config import get_settings
from backend.database import crud
from backend.database.connection import get_db
from backend.schemas import CallNotifyRequest
from backend.services import call_service, ticket_service

logger = logging.getLogger("support-bot.calls.api")
router = APIRouter(prefix="/api/calls", tags=["calls"])


@router.post("/notify")
def notify(body: CallNotifyRequest, principal: Principal = Depends(require_staff), db: Session = Depends(get_db)):
    """Staff asks the system to notify the support phone about a ticket now.
    Still obeys: ticket must be open, calling hours, and no repeat calls (unless force=true)."""
    ticket = crud.get_ticket_any(db, body.ticket_id)
    if ticket is None:
        raise HTTPException(status_code=404, detail={"code": "TICKET_NOT_FOUND", "message": "Ticket not found."})
    decision = ticket_service.escalate_ticket(db, ticket, ignore_interval=body.force)
    return decision


@router.get("")
def list_calls(ticket_id: Optional[str] = None, principal: Principal = Depends(require_staff),
               db: Session = Depends(get_db)):
    return [call_service.notification_dict(n) for n in crud.list_notifications(db, ticket_id)]


@router.get("/{call_id}/status")
def call_status(call_id: str, principal: Principal = Depends(require_staff), db: Session = Depends(get_db)):
    n = crud.get_notification(db, call_id)
    if n is None:
        raise HTTPException(status_code=404, detail={"code": "CALL_NOT_FOUND", "message": "Call not found."})
    n = call_service.refresh_status(db, n)  # providers without webhooks are polled here
    return call_service.notification_dict(n, logs=crud.list_call_logs(db, n.id))


@router.post("/webhook/twilio/status")
async def twilio_status(request: Request, db: Session = Depends(get_db)):
    """Twilio calls this as the call progresses. Requests without a valid X-Twilio-Signature are
    rejected, so nobody can fake a 'completed' status. Needs PUBLIC_BASE_URL + TWILIO_AUTH_TOKEN."""
    raw = (await request.body()).decode("utf-8", errors="replace")
    params = dict(parse_qsl(raw, keep_blank_values=True))
    base = get_settings().public_base_url.strip().rstrip("/")
    url = f"{base}{request.url.path}" if base else str(request.url)
    if not call_service.validate_twilio_signature(url, params, request.headers.get("X-Twilio-Signature", "")):
        logger.warning("Rejected call-status webhook with a bad signature")
        raise HTTPException(status_code=403, detail={"code": "BAD_SIGNATURE", "message": "Invalid signature."})
    sid, status = params.get("CallSid", ""), params.get("CallStatus", "")
    if sid and status:
        call_service.handle_provider_status(db, sid, status)
    return {"ok": True}
