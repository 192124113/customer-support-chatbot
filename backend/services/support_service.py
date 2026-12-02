"""Human-agent escalation entry point used by the chat tools and the /support endpoints.

The real work lives in ticket_service (classification, de-duplication, call rules); this module
keeps the original function names so existing code keeps working.
"""
from typing import Optional

from sqlalchemy.orm import Session

from backend.database import crud
from backend.services import ticket_service
from backend.services.ticket_service import SLA_TEXT, build_summary, ticket_dict  # noqa: F401  (re-exported)


def create_escalation(
    db: Session, customer_id: str, customer_name: str,
    conversation_id: Optional[str], issue: str,
    order_id: Optional[str] = None, priority: str = "MEDIUM",
    intent: Optional[str] = None, sentiment: str = "neutral",
) -> dict:
    customer = crud.get_customer(db, customer_id)
    return ticket_service.create_ticket(
        db, customer, issue, order_id=order_id, conversation_id=conversation_id,
        priority=priority, intent=intent, sentiment=sentiment,
    )
