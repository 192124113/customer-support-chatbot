"""Deterministic responder used when no LLM is configured (or the LLM call fails).

It uses exactly the same tools as the LLM agent, so security, confirmation and data
accuracy behave identically; only the wording is templated and the routing is by intent.
"""
import random
import re
from typing import Optional

from backend.agents.intent_classifier import ORDER_INTENTS, Intent
from backend.rag.retriever import search_policies
from backend.services.formatting import format_dt
from backend.services.ticket_classifier import is_missing_order_claim, is_security_issue, is_serious_payment_problem
from backend.tools.base import ToolContext, safe_call
from backend.tools.order_tools import (
    cancel_order_impl, create_return_request_impl, initiate_refund_impl,
)
from backend.tools.payment_tools import check_payment_status_impl
from backend.tools.shipping_tools import get_delivery_estimate_impl, track_shipment_impl
from backend.tools.support_tools import escalate_to_human_impl

ASK_ORDER = [
    "I'd be happy to help with that. Could you please share your order ID? It looks like ORD1001.",
    "Sure! Could you share your order ID (for example ORD1001) so I can look into it?",
]
_GREETING = re.compile(r"^(hi+|hello|hey+|good (morning|afternoon|evening))\b[\s!.,]*(there)?[\s!.]*$", re.I)
_THANKS = re.compile(r"^(thanks|thank you|thx|ty)\b", re.I)
_BYE = re.compile(r"^(bye|goodbye|see you|that'?s all|nothing else)\b", re.I)

OFF_TOPIC = (
    "I'm not able to help with that one, but I can help with your orders, delivery and tracking, "
    "payments, cancellations, returns and refunds, or our policies. What would you like to know?"
)


def _err(res: dict) -> Optional[str]:
    return res["message"] if "error" in res else None


def _sorry(ctx: ToolContext) -> str:
    return "I'm really sorry about the trouble. " if ctx.sentiment == "frustrated" else ""


def _raise_ticket(ctx: ToolContext, issue: str, priority: str = "MEDIUM") -> dict:
    """Creates (or re-uses) a ticket. Priority/category and whether staff get called are decided by the rules."""
    return escalate_to_human_impl(ctx, issue=issue, priority=priority)


def _ticket_line(ticket: dict) -> str:
    if ticket.get("existing"):
        return f"I already have ticket {ticket['ticket_id']} open for this, so our team is on it. {ticket['message']}"
    return f"I've raised ticket {ticket['ticket_id']} so a human agent can look into it. {ticket['message']}"


# --- handlers -------------------------------------------------------------------
def _status(ctx: ToolContext) -> str:
    t = safe_call(lambda: track_shipment_impl(ctx))
    if _err(t):
        return t["message"]
    text = f"Your order {t['order_id']} is currently {t['order_status_label']}."
    last = t.get("last_event")
    if last and t["order_status"] not in {"DELIVERED", "CANCELLED"}:
        text += f" The latest update: {last['description']} at {last['location']} ({format_dt(last['timestamp'])})."
    if t.get("note"):
        text += f" {t['note']}"
    if t["order_status"] == "DELIVERED" and t.get("delivered_at"):
        text += f" It was delivered {format_dt(t['delivered_at'])}."
    elif t.get("eta_text"):
        text += f" Estimated delivery: {t['eta_text']}."
    if t["is_delayed"]:
        text += " It looks like it's running behind schedule; I can look into the delay if you'd like."
    return text


def _delay(ctx: ToolContext, text: str = "") -> str:
    t = safe_call(lambda: track_shipment_impl(ctx))
    if _err(t):
        return t["message"]
    if is_missing_order_claim(text, t["order_status"]):  # lost, or "delivered" but never received
        ticket = _raise_ticket(ctx, f"Order {t['order_id']} reported missing/not received. Customer said: {text}", "HIGH")
        return (f"{_sorry(ctx)}I'm really sorry about this, that's not the experience we want you to have. "
                f"{_ticket_line(ticket)} We'll investigate with the courier.")
    if t["order_status"] in {"DELIVERED", "CANCELLED"}:
        return f"Order {t['order_id']} is {t['order_status_label']}, so there's nothing pending on delivery."
    if t["is_delayed"]:
        reason = f"{t['delay_reason']}." if t.get("delay_reason") else "The carrier hasn't shared a reason."
        eta = f" The original estimate was {t['eta_text']}." if t.get("eta_text") else ""
        return (f"{_sorry(ctx)}I'm sorry about the delay with order {t['order_id']}. "
                f"Here's what the latest shipment information says: {reason}{eta} "
                "I don't have a confirmed new delivery date yet. Would you like me to escalate this "
                "to a human agent so they can follow up with the carrier?")
    return (f"Good news: order {t['order_id']} is {t['order_status_label']} and still on schedule. "
            f"Estimated delivery: {t['eta_text'] or 'not available yet'}.")


def _estimate(ctx: ToolContext) -> str:
    e = safe_call(lambda: get_delivery_estimate_impl(ctx))
    if _err(e):
        return e["message"]
    if e["order_status"] == "DELIVERED":
        return f"Order {e['order_id']} has already been delivered ({format_dt(e['delivered_at'])})."
    if e["order_status"] == "CANCELLED":
        return f"Order {e['order_id']} was cancelled, so there's no delivery scheduled."
    if e["is_delayed"]:
        return _delay(ctx)
    if not e["eta_text"]:
        return f"Order {e['order_id']} is {e['order_status_label']} and doesn't have a delivery estimate yet."
    return f"Your order {e['order_id']} is expected {e['eta_text']}."


def _action(ctx: ToolContext, fn, intro: str = "") -> str:
    res = safe_call(lambda: fn(ctx))
    if _err(res):
        return res["message"]
    if res["status"] == "NOT_ELIGIBLE":
        return f"{intro}{res['message']} If you'd like, I can connect you with a human agent."
    p = ctx.ui["pending"]
    return (f"{intro}I can {p['description']}. "
            "Please reply YES to confirm, or NO to leave things as they are.")


def _cancel(ctx):
    return _action(ctx, lambda c: cancel_order_impl(c, reason="Customer asked to cancel"), "")


def _refund(ctx):
    return _action(ctx, lambda c: initiate_refund_impl(c, reason="Customer asked for a refund"), _sorry(ctx))


def _return(ctx):
    return _action(ctx, lambda c: create_return_request_impl(c, reason="Customer asked to return"), "")


def _damaged_or_wrong(ctx: ToolContext, reason: str) -> str:
    res = safe_call(lambda: create_return_request_impl(ctx, reason=reason))
    if _err(res):
        return res["message"]
    if res["status"] == "NOT_ELIGIBLE":
        ticket = escalate_to_human_impl(ctx, issue=f"{reason}. {res['message']}", priority="HIGH")
        return (f"I'm so sorry about that. {res['message']} I've raised ticket {ticket['ticket_id']} "
                f"so a human agent can sort this out for you. {ticket['message']}")
    p = ctx.ui["pending"]
    return (f"I'm so sorry about that, that's not the experience we want you to have. "
            f"I can set up a return for you: {p['description']}. Our policy lets you choose a free "
            "replacement or a full refund once the item is picked up. Reply YES to confirm the "
            "return request, or NO if you'd prefer something else.")


def _payment(ctx: ToolContext, text: str = "") -> str:
    p = safe_call(lambda: check_payment_status_impl(ctx))
    if _err(p):
        return p["message"]
    status, oid = p["payment_status"], p["order_id"]
    if is_serious_payment_problem(text):  # double charge / money taken: needs a person, urgently
        ticket = _raise_ticket(ctx, f"Payment problem on order {oid} (status {status}). Customer said: {text}", "CRITICAL")
        return (f"{_sorry(ctx)}I'm sorry about that. {_ticket_line(ticket)} I've marked it as urgent. "
                "Please don't share card numbers, CVV or OTPs in this chat.")
    if status == "PAID":
        return f"Your payment of {p['amount_display']} for order {oid} was received via {p['method']}."
    if status == "PENDING":
        if p["method"] == "COD":
            return f"Order {oid} is cash on delivery, so {p['amount_display']} will be collected when it's delivered."
        return f"The payment for order {oid} is still pending. It can take a little while to confirm."
    if status == "FAILED":
        return (f"The payment for order {oid} didn't go through: {p['failure_reason'] or 'the payment failed'}. "
                "If any money was deducted, it's reversed automatically within 5 to 7 business days. "
                "You can retry the payment or cancel the order. Would you like me to cancel it?")
    if status == "REFUND_PENDING":
        return f"A refund of {p['amount_display']} for order {oid} is being processed. It takes 5 to 7 business days to reach your account."
    if status == "REFUNDED":
        return f"The refund of {p['amount_display']} for order {oid} has been completed."
    return p.get("message", "I couldn't find a payment record for that order.")


def _excerpt(text: str, limit: int = 450) -> str:
    lines = [ln for ln in text.splitlines() if not ln.startswith(("#", "["))]
    body = " ".join(ln.strip() for ln in lines if ln.strip())
    if len(body) <= limit:
        return body
    cut = body[:limit]
    end = max(cut.rfind(". "), cut.rfind("."))
    return cut[: end + 1] if end > 120 else cut.rstrip() + "..."


def _faq(ctx: ToolContext, text: str) -> str:
    # best chunk = most word overlap with the question, ties broken by vector distance
    ranked = sorted(
        search_policies(text, k=4), key=lambda h: (-h["overlap"], h.get("distance") or 0)
    )
    if not ranked or ranked[0]["overlap"] < 1:
        return OFF_TOPIC  # nothing in the knowledge base relates to this question
    best = ranked[0]
    return f"{_excerpt(best['text'])}\n\nIs there anything else I can help you with?"


def _complaint(ctx: ToolContext, text: str = "") -> str:
    ticket = _raise_ticket(ctx, f"Customer complaint: {text}", "HIGH")
    return ("I'm really sorry you've had this experience, and I want to put it right. "
            f"{_ticket_line(ticket)} If you can tell me what happened (and the order ID if it's about an order), "
            "I'll add it so you don't have to repeat yourself.")


def _security(ctx: ToolContext, text: str) -> str:
    ticket = _raise_ticket(ctx, f"Possible fraud / security problem. Customer said: {text}", "CRITICAL")
    return ("I'm sorry, that sounds worrying, and I've marked it as urgent. "
            f"{_ticket_line(ticket)} Please don't share card numbers, CVV, OTPs or passwords here, "
            "and if you think your card was misused, contact your bank straight away.")


def _human(ctx: ToolContext) -> str:
    ticket = escalate_to_human_impl(
        ctx, issue="Customer asked to speak with a human agent",
        priority="HIGH" if ctx.sentiment == "frustrated" else "MEDIUM")
    return (f"Of course. I've passed your case to our support team with a summary of this conversation, "
            f"so you won't need to repeat yourself. Your ticket ID is {ticket['ticket_id']}. {ticket['message']}")


# --- entry point ------------------------------------------------------------------
def respond(ctx: ToolContext, text: str, intent: Intent) -> str:
    stripped = text.strip()
    if _GREETING.match(stripped):
        return f"Hi {ctx.customer_name.split()[0]}! I'm your support assistant. How can I help you today?"
    if _THANKS.match(stripped):
        return "You're very welcome! Is there anything else I can help you with?"
    if _BYE.match(stripped):
        return "Thanks for reaching out. Have a wonderful day!"

    if is_security_issue(stripped):
        return _security(ctx, stripped)
    if intent == Intent.HUMAN_SUPPORT:
        return _human(ctx)
    if intent in ORDER_INTENTS and not ctx.current_order_id:
        return _sorry(ctx) + random.choice(ASK_ORDER)

    if intent == Intent.ORDER_STATUS:
        return _status(ctx)
    if intent == Intent.ORDER_DELAY:
        return _delay(ctx, stripped)
    if intent == Intent.DELIVERY_ESTIMATE:
        return _estimate(ctx)
    if intent == Intent.ORDER_CANCELLATION:
        return _cancel(ctx)
    if intent == Intent.REFUND_REQUEST:
        return _refund(ctx)
    if intent == Intent.RETURN_REQUEST:
        return _return(ctx)
    if intent == Intent.DAMAGED_PRODUCT:
        return _damaged_or_wrong(ctx, "Customer received a damaged product")
    if intent == Intent.WRONG_PRODUCT:
        return _damaged_or_wrong(ctx, "Customer received the wrong product")
    if intent == Intent.PAYMENT_ISSUE:
        return _payment(ctx, stripped)
    if intent == Intent.CUSTOMER_COMPLAINT:
        return _complaint(ctx, stripped)
    return _faq(ctx, text)  # GENERAL_FAQ, PRODUCT_INFORMATION, SHIPPING_INFORMATION
