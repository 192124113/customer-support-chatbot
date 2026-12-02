"""Support tickets: creation (with classification, de-duplication, consent), escalation, resolution.

Creating a ticket is the only place that decides *what* the problem is and how urgent. Whether a
phone rings is then decided separately by call_service.evaluate_and_notify().
"""
import logging
import uuid
from typing import Optional

from sqlalchemy.orm import Session

from backend.agents.llm import get_llm
from backend.database import crud, models
from backend.services import call_service, safety
from backend.services.ticket_classifier import (
    classify_ticket, max_priority, normalize_priority, priority_rank,
)
from backend.timeutil import utcnow

logger = logging.getLogger("support-bot.tickets")

SLA_TEXT = "A human agent will review your case and get back to you within 24 hours."


# --- summary --------------------------------------------------------------------------------
def _transcript(db: Session, conversation_id: Optional[str], limit: int = 12) -> str:
    if not conversation_id:
        return ""
    lines = []
    for m in crud.recent_messages(db, conversation_id, limit):
        who = "Customer" if m.role == "user" else "Assistant"
        lines.append(f"{who}: {m.content[:300]}")
    return "\n".join(lines)


def build_summary(
    db: Session, conversation_id: Optional[str], issue: str,
    customer_name: str, order_id: Optional[str],
) -> str:
    transcript = _transcript(db, conversation_id)
    llm = get_llm()
    if llm is not None and transcript:
        try:
            prompt = (
                "Summarise this customer-support conversation for a human agent in 3-4 short "
                "sentences: the customer's problem, the order involved, what the assistant "
                "already tried, and what is still unresolved. Do not invent facts.\n\n"
                f"Order: {order_id or 'unknown'}\nStated issue: {issue}\n\n{transcript}"
            )
            text = llm.invoke(prompt).content
            if isinstance(text, str) and text.strip():
                return text.strip()
        except Exception:  # noqa: BLE001
            logger.exception("LLM summary failed; using plain summary")
    header = f"Customer: {customer_name}. Order: {order_id or 'not specified'}. Issue: {issue}."
    return f"{header}\nRecent conversation:\n{transcript}" if transcript else header


# --- output ---------------------------------------------------------------------------------
def ticket_dict(ticket: models.SupportTicket, internal: bool = False, existing: bool = False) -> dict:
    """Customers get the first block. Staff (internal=True) also get contact and call details."""
    d = {
        "ticket_id": ticket.id,
        "status": ticket.status,
        "priority": ticket.priority,
        "category": ticket.category,
        "order_id": ticket.order_id,
        "issue": ticket.issue,
        "summary": ticket.summary,
        "created_at": ticket.created_at.isoformat(),
        "message": SLA_TEXT,
        "existing": existing,
    }
    if internal:
        d.update(
            customer_id=ticket.customer_id,
            customer_email=ticket.customer_email,
            customer_phone=ticket.customer_phone,  # only ever set with the customer's consent
            callback_consent=bool(ticket.callback_consent),
            conversation_id=ticket.conversation_id,
            call_status=ticket.call_status,
            last_call_at=ticket.last_call_at.isoformat() if ticket.last_call_at else None,
            escalated_at=ticket.escalated_at.isoformat() if ticket.escalated_at else None,
            escalation_count=ticket.escalation_count or 0,
            resolved_at=ticket.resolved_at.isoformat() if ticket.resolved_at else None,
            assigned_agent_id=ticket.assigned_agent_id,
        )
    return d


# --- create ---------------------------------------------------------------------------------
def create_ticket(
    db: Session,
    customer: models.Customer,
    issue: str,
    order_id: Optional[str] = None,
    conversation_id: Optional[str] = None,
    priority: Optional[str] = None,
    category: Optional[str] = None,
    intent: Optional[str] = None,
    sentiment: str = "neutral",
    callback_consent: bool = False,
    trigger_call: bool = True,
) -> dict:
    """Creates (or re-uses) a ticket and evaluates the escalation rules. Never raises because of
    the telephony side: a failed call must not stop the customer getting their ticket id."""
    issue = safety.sanitize_message(issue)[:500] or "Customer requested human assistance"

    # only attach an order that really belongs to this customer
    order = crud.get_order_owned(db, order_id, customer.id) if order_id else None
    order_id = order.id if order else None

    cat, auto_priority = classify_ticket(issue, intent, sentiment, order.status if order else None)
    category = category or cat
    final_priority = max_priority(auto_priority, normalize_priority(priority, "LOW"))

    duplicate = crud.find_open_duplicate(db, customer.id, category, order_id, conversation_id)
    if duplicate is not None:
        upgraded = priority_rank(final_priority) > priority_rank(duplicate.priority)
        if upgraded:
            duplicate.priority = final_priority
            db.commit()
            evaluate_escalation(db, duplicate)  # a more urgent version of the same problem may now qualify
        return ticket_dict(duplicate, existing=True)

    summary = build_summary(db, conversation_id, issue, customer.name, order_id)
    ticket = crud.create_ticket(
        db,
        id=f"TKT-{uuid.uuid4().hex[:8].upper()}",
        customer_id=customer.id,
        conversation_id=conversation_id,
        order_id=order_id,
        issue=issue,
        summary=summary,
        priority=final_priority,
        category=category,
        customer_email=customer.email,
        # a customer's own phone number is stored only if they agreed to be called back
        customer_phone=customer.phone if callback_consent else None,
        callback_consent=bool(callback_consent),
        call_status="NOT_REQUIRED",
        escalation_count=0,
    )
    if trigger_call:
        evaluate_escalation(db, ticket)
    return ticket_dict(ticket)


def evaluate_escalation(db: Session, ticket: models.SupportTicket, manual: bool = False, ignore_interval: bool = False) -> dict:
    try:
        return call_service.evaluate_and_notify(db, ticket, manual=manual, ignore_interval=ignore_interval)
    except Exception:  # noqa: BLE001
        db.rollback()
        logger.exception("Escalation evaluation failed for %s", ticket.id)
        return {"called": False, "reason": "internal_error", "notification_id": None, "notification_status": None}


# --- staff actions ----------------------------------------------------------------------------
def escalate_ticket(
    db: Session, ticket: models.SupportTicket, priority: Optional[str] = None,
    ignore_interval: bool = False,
) -> dict:
    """A staff member escalates: priority may be raised, the threshold is skipped, but the open-ticket,
    calling-hours and no-repeat-calls rules still apply."""
    if priority:
        new = max_priority(ticket.priority, normalize_priority(priority))
        if new != ticket.priority:
            ticket.priority = new
            db.commit()
    return evaluate_escalation(db, ticket, manual=True, ignore_interval=ignore_interval)


def resolve_ticket(db: Session, ticket: models.SupportTicket, agent_id: Optional[str] = None) -> dict:
    if ticket.status != "RESOLVED":
        ticket.status = "RESOLVED"
        ticket.resolved_at = utcnow()
        ticket.assigned_agent_id = agent_id or ticket.assigned_agent_id
        db.commit()
        call_service.cancel_open_notifications(db, ticket)  # queued retries stop here
    return ticket_dict(ticket, internal=True)
