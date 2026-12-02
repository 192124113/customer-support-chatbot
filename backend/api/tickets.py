"""Ticket endpoints.

Customers: create tickets, see only their own.
Staff (agent/admin): see all, escalate, resolve, and see contact + call details.
"""
import logging
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from backend.api.deps import Principal, chat_rate_limit, get_principal, require_staff
from backend.database import crud, models
from backend.database.connection import get_db
from backend.schemas import TicketCreateRequest, TicketEscalateRequest
from backend.services import call_service, order_service, ticket_cleanup, ticket_service

logger = logging.getLogger("support-bot.tickets.api")
router = APIRouter(prefix="/api/tickets", tags=["tickets"])

_NOT_FOUND = {"code": "TICKET_NOT_FOUND", "message": "Ticket not found."}


def _load(db: Session, ticket_id: str, principal: Principal) -> models.SupportTicket:
    ticket = crud.get_ticket_any(db, ticket_id)
    owns = principal.customer is not None and ticket is not None and ticket.customer_id == principal.customer.id
    if ticket is None or not (principal.is_staff or owns):
        raise HTTPException(status_code=404, detail=_NOT_FOUND)  # same answer for "not yours"
    return ticket


@router.post("/create", status_code=201)
def create_ticket(
    body: TicketCreateRequest,
    customer: models.Customer = Depends(chat_rate_limit),
    db: Session = Depends(get_db),
):
    order_id = None
    if body.order_id:
        order_id = order_service.get_order_details(db, customer.id, body.order_id)["order_id"]  # format + ownership
    if body.conversation_id and crud.get_conversation(db, body.conversation_id, customer.id) is None:
        raise HTTPException(status_code=404, detail={"code": "CONVERSATION_NOT_FOUND",
                                                     "message": "That conversation doesn't exist."})
    return ticket_service.create_ticket(
        db, customer, body.issue, order_id=order_id, conversation_id=body.conversation_id,
        callback_consent=body.callback_consent,
    )


@router.get("")
def list_tickets(
    status: Optional[str] = None,
    priority: Optional[str] = None,
    principal: Principal = Depends(get_principal),
    db: Session = Depends(get_db),
):
    if principal.is_staff:
        return [ticket_service.ticket_dict(t, internal=True) for t in crud.list_all_tickets(db, status, priority)]
    return [ticket_service.ticket_dict(t) for t in crud.list_tickets(db, principal.customer.id)]


@router.get("/{ticket_id}")
def get_ticket(ticket_id: str, principal: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    ticket = _load(db, ticket_id, principal)
    data = ticket_service.ticket_dict(ticket, internal=principal.is_staff)
    if principal.is_staff:
        data["notifications"] = [call_service.notification_dict(n) for n in crud.list_notifications(db, ticket.id)]
    return data


@router.post("/{ticket_id}/escalate")
def escalate(
    ticket_id: str,
    body: TicketEscalateRequest = TicketEscalateRequest(),
    principal: Principal = Depends(require_staff),
    db: Session = Depends(get_db),
):
    ticket = _load(db, ticket_id, principal)
    decision = ticket_service.escalate_ticket(db, ticket, body.priority)
    db.refresh(ticket)
    return {"ticket": ticket_service.ticket_dict(ticket, internal=True), "call": decision}


@router.post("/{ticket_id}/resolve")
def resolve(ticket_id: str, principal: Principal = Depends(require_staff), db: Session = Depends(get_db)):
    ticket = _load(db, ticket_id, principal)
    return ticket_service.resolve_ticket(db, ticket, principal.agent_id)


class PurgeRequest(BaseModel):
    older_than_days: int = Field(default=30, ge=1, le=3650)
    include_open: bool = Field(default=False, description="Also delete unresolved tickets (old test data)")


@router.delete("/{ticket_id}")
def delete_ticket(
    ticket_id: str,
    force: bool = False,
    principal: Principal = Depends(require_staff),
    db: Session = Depends(get_db),
):
    """Staff: permanently delete a ticket with its call notifications and logs.
    Open tickets are refused unless force=true."""
    ticket = _load(db, ticket_id, principal)
    if not force and not ticket_cleanup.is_final(ticket):
        raise HTTPException(status_code=409, detail={
            "code": "TICKET_NOT_RESOLVED",
            "message": "This ticket is still open. Resolve it first, or confirm deleting it anyway."})
    removed = ticket_cleanup.delete_ticket(db, ticket)
    logger.info("Ticket %s deleted by %s (force=%s) %s", ticket_id, principal.agent_id, force, removed)
    return {"deleted": ticket_id, "removed": removed}


@router.post("/purge")
def purge_old_tickets(
    body: PurgeRequest,
    principal: Principal = Depends(require_staff),
    db: Session = Depends(get_db),
):
    """Staff: delete resolved tickets older than N days (include_open=true: unresolved ones too)."""
    result = ticket_cleanup.purge_old(db, body.older_than_days, body.include_open)
    logger.info("Ticket purge by %s: %s", principal.agent_id, result)
    return result
