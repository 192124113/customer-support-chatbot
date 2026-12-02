"""Small, single-purpose database helpers. No business rules live here."""
from datetime import timedelta
from typing import Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.database import models
from backend.timeutil import utcnow


# --- customers -------------------------------------------------------------
def get_customer(db: Session, customer_id: str) -> Optional[models.Customer]:
    return db.get(models.Customer, customer_id)


def get_customer_by_email(db: Session, email: str) -> Optional[models.Customer]:
    return db.scalars(
        select(models.Customer).where(models.Customer.email == email.lower().strip())
    ).first()


# --- orders (ownership is enforced in the query itself) ----------------------
def get_order_owned(db: Session, order_id: str, customer_id: str) -> Optional[models.Order]:
    return db.scalars(
        select(models.Order).where(
            models.Order.id == order_id, models.Order.customer_id == customer_id
        )
    ).first()


def list_orders(db: Session, customer_id: str) -> list[models.Order]:
    return list(
        db.scalars(
            select(models.Order)
            .where(models.Order.customer_id == customer_id)
            .order_by(models.Order.placed_at.desc())
        )
    )


# --- conversations / messages ------------------------------------------------
def create_conversation(db: Session, customer_id: str) -> models.Conversation:
    conv = models.Conversation(customer_id=customer_id)
    db.add(conv)
    db.commit()
    return conv


def get_conversation(
    db: Session, conversation_id: str, customer_id: str
) -> Optional[models.Conversation]:
    return db.scalars(
        select(models.Conversation).where(
            models.Conversation.id == conversation_id,
            models.Conversation.customer_id == customer_id,
        )
    ).first()


def delete_conversation(db: Session, conv: models.Conversation) -> None:
    for p in db.scalars(
        select(models.PendingAction).where(models.PendingAction.conversation_id == conv.id)
    ):
        db.delete(p)
    db.delete(conv)
    db.commit()


def add_message(
    db: Session, conversation_id: str, role: str, content: str, intent: Optional[str] = None
) -> models.Message:
    msg = models.Message(
        conversation_id=conversation_id, role=role, content=content, intent=intent
    )
    db.add(msg)
    db.commit()
    return msg


def recent_messages(db: Session, conversation_id: str, limit: int) -> list[models.Message]:
    rows = list(
        db.scalars(
            select(models.Message)
            .where(models.Message.conversation_id == conversation_id)
            .order_by(models.Message.id.desc())
            .limit(limit)
        )
    )
    rows.reverse()
    return rows


def last_user_intent(db: Session, conversation_id: str, allowed: set[str]) -> Optional[str]:
    rows = db.scalars(
        select(models.Message)
        .where(
            models.Message.conversation_id == conversation_id,
            models.Message.role == "user",
            models.Message.intent.is_not(None),
        )
        .order_by(models.Message.id.desc())
        .limit(10)
    )
    for m in rows:
        if m.intent in allowed:
            return m.intent
    return None


def set_current_order(db: Session, conv: models.Conversation, order_id: str) -> None:
    if conv.current_order_id != order_id:
        conv.current_order_id = order_id
        db.commit()


# --- pending (needs-confirmation) actions ------------------------------------
def create_pending(
    db: Session, conversation_id: str, customer_id: str, action_type: str,
    order_id: str, reason: str,
) -> models.PendingAction:
    # only one open confirmation per conversation
    for old in db.scalars(
        select(models.PendingAction).where(
            models.PendingAction.conversation_id == conversation_id,
            models.PendingAction.status == "PENDING",
        )
    ):
        old.status = "REPLACED"
    pending = models.PendingAction(
        conversation_id=conversation_id, customer_id=customer_id,
        action_type=action_type, order_id=order_id, reason=reason,
    )
    db.add(pending)
    db.commit()
    return pending


def get_active_pending(
    db: Session, conversation_id: str, ttl_minutes: int
) -> Optional[models.PendingAction]:
    pending = db.scalars(
        select(models.PendingAction)
        .where(
            models.PendingAction.conversation_id == conversation_id,
            models.PendingAction.status == "PENDING",
        )
        .order_by(models.PendingAction.id.desc())
    ).first()
    if pending and pending.created_at < utcnow() - timedelta(minutes=ttl_minutes):
        pending.status = "EXPIRED"
        db.commit()
        return None
    return pending


def resolve_pending(db: Session, pending: models.PendingAction, status: str) -> None:
    pending.status = status
    db.commit()


# --- tickets ------------------------------------------------------------------
def create_ticket(db: Session, **fields) -> models.SupportTicket:
    ticket = models.SupportTicket(**fields)
    db.add(ticket)
    db.commit()
    return ticket


def list_tickets(db: Session, customer_id: str) -> list[models.SupportTicket]:
    return list(
        db.scalars(
            select(models.SupportTicket)
            .where(models.SupportTicket.customer_id == customer_id)
            .order_by(models.SupportTicket.created_at.desc())
        )
    )


def get_ticket(db: Session, ticket_id: str, customer_id: str) -> Optional[models.SupportTicket]:
    return db.scalars(
        select(models.SupportTicket).where(
            models.SupportTicket.id == ticket_id,
            models.SupportTicket.customer_id == customer_id,
        )
    ).first()


# --- tickets: lookups used by the escalation code -----------------------------------
def get_ticket_any(db: Session, ticket_id: str) -> Optional[models.SupportTicket]:
    """No ownership check: for staff and background jobs only."""
    return db.get(models.SupportTicket, ticket_id)


def list_all_tickets(
    db: Session, status: Optional[str] = None, priority: Optional[str] = None, limit: int = 100
) -> list[models.SupportTicket]:
    q = select(models.SupportTicket).order_by(models.SupportTicket.created_at.desc()).limit(limit)
    if status:
        q = q.where(models.SupportTicket.status == status.upper())
    if priority:
        q = q.where(models.SupportTicket.priority == priority.upper())
    return list(db.scalars(q))


def find_open_duplicate(
    db: Session, customer_id: str, category: str, order_id: Optional[str],
    conversation_id: Optional[str], window_hours: int = 24,
) -> Optional[models.SupportTicket]:
    """An open ticket of the same kind for the same order (or conversation) = the same problem."""
    q = select(models.SupportTicket).where(
        models.SupportTicket.customer_id == customer_id,
        models.SupportTicket.category == category,
        models.SupportTicket.status == "OPEN",
        models.SupportTicket.created_at >= utcnow() - timedelta(hours=window_hours),
    )
    if order_id:
        q = q.where(models.SupportTicket.order_id == order_id)
    elif conversation_id:
        q = q.where(models.SupportTicket.conversation_id == conversation_id)
    else:
        return None
    return db.scalars(q.order_by(models.SupportTicket.created_at.desc())).first()


# --- staff ------------------------------------------------------------------------
def get_agent(db: Session, agent_id: str) -> Optional[models.SupportAgent]:
    return db.get(models.SupportAgent, agent_id)


def get_agent_by_email(db: Session, email: str) -> Optional[models.SupportAgent]:
    return db.scalars(
        select(models.SupportAgent).where(models.SupportAgent.email == email.lower().strip())
    ).first()


# --- call notifications -------------------------------------------------------------
def get_notification(db: Session, notification_id: str) -> Optional[models.CallNotification]:
    return db.get(models.CallNotification, notification_id)


def get_notification_by_key(db: Session, key: str) -> Optional[models.CallNotification]:
    return db.scalars(
        select(models.CallNotification).where(models.CallNotification.idempotency_key == key)
    ).first()


def get_notification_by_sid(db: Session, sid: str) -> Optional[models.CallNotification]:
    return db.scalars(
        select(models.CallNotification).where(models.CallNotification.provider_call_sid == sid)
    ).first()


def list_notifications(
    db: Session, ticket_id: Optional[str] = None, limit: int = 100
) -> list[models.CallNotification]:
    q = select(models.CallNotification).order_by(models.CallNotification.created_at.desc()).limit(limit)
    if ticket_id:
        q = q.where(models.CallNotification.ticket_id == ticket_id)
    return list(db.scalars(q))


def add_call_log(
    db: Session, notification_id: str, event: str, status: Optional[str] = None,
    detail: Optional[str] = None,
) -> None:
    db.add(models.CallLog(
        notification_id=notification_id, event=event, status=status,
        detail=(detail or "")[:300] or None,
    ))
    db.commit()


def list_call_logs(db: Session, notification_id: str) -> list[models.CallLog]:
    return list(db.scalars(
        select(models.CallLog)
        .where(models.CallLog.notification_id == notification_id)
        .order_by(models.CallLog.id)
    ))
