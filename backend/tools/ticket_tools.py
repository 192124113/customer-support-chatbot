"""Ticket and support-call tools for the LangChain agent.

Safety design: the agent may *request* these, but the rules live in code (ticket_service /
call_service): priority is decided by the rule-based classifier, a call needs an eligible priority,
calling hours and no recent call, and tickets belong to the signed-in customer. So even if the model
is talked into "call support for everything", at most the normal rules apply.
"""
from typing import Optional

from pydantic import BaseModel, Field

from backend.database import crud
from backend.services import ticket_service
from backend.services.order_service import OrderError
from backend.services.ticket_classifier import classify_ticket
from backend.tools.base import ToolContext, make_tool


class ClassifyInput(BaseModel):
    issue: str = Field(description="What the customer reported, in one or two sentences.")
    order_id: Optional[str] = Field(default=None, description="Related order ID, if any.")


class CreateTicketInput(ClassifyInput):
    consent_to_callback: bool = Field(
        default=False,
        description="True only if the customer explicitly agreed to be called back on their phone.",
    )


class TicketIdInput(BaseModel):
    ticket_id: Optional[str] = Field(default=None, description="Ticket ID like TKT-1A2B3C4D. Omit for the latest ticket.")


def _order_status(ctx: ToolContext, order_id: Optional[str]) -> Optional[str]:
    oid = (order_id or ctx.current_order_id or "").strip()
    order = crud.get_order_owned(ctx.db, oid, ctx.customer_id) if oid else None
    return order.status if order else None


def classify_ticket_priority_impl(ctx: ToolContext, issue: str, order_id: Optional[str] = None) -> dict:
    category, priority = classify_ticket(issue, ctx.intent, ctx.sentiment, _order_status(ctx, order_id))
    return {"category": category, "priority": priority}


def generate_ticket_summary_impl(ctx: ToolContext, issue: str, order_id: Optional[str] = None) -> dict:
    oid = order_id or ctx.current_order_id
    return {"summary": ticket_service.build_summary(ctx.db, ctx.conversation_id, issue, ctx.customer_name, oid)}


def create_support_ticket_impl(
    ctx: ToolContext, issue: str, order_id: Optional[str] = None, consent_to_callback: bool = False
) -> dict:
    customer = crud.get_customer(ctx.db, ctx.customer_id)
    ticket = ticket_service.create_ticket(
        ctx.db, customer, issue, order_id=order_id or ctx.current_order_id,
        conversation_id=ctx.conversation_id, intent=ctx.intent, sentiment=ctx.sentiment,
        callback_consent=consent_to_callback,
    )
    ctx.ui["ticket"] = ticket
    return {
        "ticket_id": ticket["ticket_id"], "priority": ticket["priority"], "category": ticket["category"],
        "already_existed": ticket["existing"], "message": ticket["message"],
    }


def _latest_ticket(ctx: ToolContext, ticket_id: Optional[str]):
    if ticket_id:
        ticket = crud.get_ticket(ctx.db, ticket_id.strip().upper(), ctx.customer_id)  # owner only
    else:
        tickets = crud.list_tickets(ctx.db, ctx.customer_id)
        ticket = tickets[0] if tickets else None
    if ticket is None:
        raise OrderError("TICKET_NOT_FOUND", "I couldn't find that ticket on your account.", 404)
    return ticket


def initiate_support_call_impl(ctx: ToolContext, ticket_id: Optional[str] = None) -> dict:
    """Asks the system to alert the support team about the customer's own ticket. The usual rules
    decide whether a call really happens; the customer is never given the support phone number."""
    ticket = _latest_ticket(ctx, ticket_id)
    if (ticket.escalation_count or 0) > 0:  # customers can't trigger repeat calls; only staff re-escalate
        decision = {"called": False, "reason": "already_notified"}
    else:
        decision = ticket_service.evaluate_escalation(ctx.db, ticket)  # same rules as automatic escalation
    notified = decision["called"] or decision["reason"] in {"recently_called", "already_notified"}
    return {
        "ticket_id": ticket.id,
        "support_team_alerted": notified,
        "reason": decision["reason"],
        "message": (
            "The support team has been alerted about this ticket." if notified
            else "The ticket is recorded and a human agent will review it; no urgent call was needed."
        ),
    }


def check_call_status_impl(ctx: ToolContext, ticket_id: Optional[str] = None) -> dict:
    """Customer-safe status only: no provider ids, numbers or call logs."""
    ticket = _latest_ticket(ctx, ticket_id)
    human = {
        "CALL_COMPLETED": "The support team was notified by phone.",
        "CALLING": "The support team is being notified right now.",
        "RETRY_PENDING": "The support team is being notified (retrying).",
        "FALLBACK_NOTIFIED": "The support team was notified through the dashboard.",
    }.get(ticket.call_status or "", "The ticket is waiting for a human agent to review it.")
    return {"ticket_id": ticket.id, "ticket_status": ticket.status, "notification": human}


def make_ticket_tools(ctx: ToolContext) -> list:
    return [
        make_tool(ctx, "classify_ticket_priority",
                  "Work out the category and priority (LOW/MEDIUM/HIGH/CRITICAL) of a customer problem "
                  "without creating a ticket.", ClassifyInput, classify_ticket_priority_impl),
        make_tool(ctx, "generate_ticket_summary",
                  "Write a short summary of the conversation for a human agent.",
                  ClassifyInput, generate_ticket_summary_impl),
        make_tool(ctx, "create_support_ticket",
                  "Create a tracked support ticket for a real problem you cannot solve yourself "
                  "(missing order, damaged or wrong item, serious payment problem, serious complaint). "
                  "Do NOT use it for ordinary questions, order status, or policy questions. The system "
                  "decides priority and whether staff are called.",
                  CreateTicketInput, create_support_ticket_impl),
        make_tool(ctx, "initiate_support_call",
                  "Alert the support team about the customer's existing ticket. Only for urgent tickets "
                  "(missing orders, payment/fraud problems); the system applies call rules and may decline.",
                  TicketIdInput, initiate_support_call_impl),
        make_tool(ctx, "check_call_status",
                  "Check whether the support team has been notified about the customer's ticket.",
                  TicketIdInput, check_call_status_impl),
    ]
