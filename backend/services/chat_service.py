"""Orchestrates one chat turn.

Order of checks (cheapest / most important first):
  1. sanitise input, ownership of the conversation
  2. prompt-injection guard
  3. malformed order id -> ask again
  4. pending confirmation? YES/NO is handled here, in code, without the LLM
  5. classify intent + sentiment
  6. run the agent (LLM or rule-based) with per-request, customer-bound tools
  7. persist both messages and return reply + UI data
"""
import logging
import time
from typing import Optional

from sqlalchemy.orm import Session

from backend.agents import customer_agent
from backend.agents.intent_classifier import (
    ORDER_INTENTS, Intent, IntentResult, classify_intent, classify_with_llm, detect_sentiment,
)
from backend.agents.llm import get_llm
from backend.config import get_settings
from backend.database import crud, models
from backend.services import order_service, safety
from backend.services.order_service import OrderError
from backend.tools.base import ToolContext

logger = logging.getLogger("support-bot.chat")

INJECTION_REPLY = (
    "I can't help with that request. I'm able to help with your own orders, delivery, payments, "
    "returns, refunds and our policies. What can I do for you?"
)
FALLBACK_REPLY = (
    "I'm sorry, I ran into a problem while handling that and I don't want to give you wrong "
    "information. Please try again in a moment, or ask me to connect you with a human agent."
)
BAD_ORDER_ID_REPLY = (
    "That doesn't look like a valid order ID. Order IDs look like ORD1001. "
    "Could you check it and send it again?"
)


class ConversationNotFound(Exception):
    pass


def _execute_pending(db: Session, ctx: ToolContext, pending: models.PendingAction) -> str:
    """Runs a confirmed action. Eligibility is re-checked inside the order service."""
    try:
        if pending.action_type == "CANCEL_ORDER":
            r = order_service.execute_cancellation(db, ctx.customer_id, pending.order_id, pending.reason)
            msg = f"Done. Order {r['order_id']} has been cancelled."
            if r["refund"]:
                msg += (f" A refund of {r['refund']['amount_display']} has been started "
                        f"(reference {r['refund']['refund_id']}). It reaches your original payment "
                        "method in 5 to 7 business days.")
        elif pending.action_type == "REFUND":
            r = order_service.execute_refund(db, ctx.customer_id, pending.order_id, pending.reason)
            msg = (f"Done. Your refund of {r['amount_display']} for order {r['order_id']} has been "
                   f"started (reference {r['refund_id']}). It takes 5 to 7 business days to reach "
                   "your original payment method.")
        elif pending.action_type == "RETURN":
            r = order_service.execute_return(db, ctx.customer_id, pending.order_id, pending.reason)
            msg = (f"Done. Your return request {r['return_id']} for order {r['order_id']} has been "
                   "created. A pickup will be scheduled within 2 business days; please keep the item "
                   "packed with its original packaging. Your refund or replacement follows once it "
                   "passes our quality check.")
        else:
            raise OrderError("UNKNOWN_ACTION", "I couldn't complete that action.", 400)
    except OrderError as exc:
        crud.resolve_pending(db, pending, "FAILED")
        return exc.message
    crud.resolve_pending(db, pending, "EXECUTED")
    try:
        ctx.ui["order"] = order_service.get_order_details(db, ctx.customer_id, pending.order_id)
    except OrderError:
        pass
    return msg + " Is there anything else I can help you with?"


def _finish(
    db: Session, conv: models.Conversation, ctx: ToolContext,
    user_text: str, reply: str, intent: Optional[Intent],
) -> dict:
    crud.add_message(db, conv.id, "user", user_text, intent.value if intent else None)
    crud.add_message(db, conv.id, "assistant", reply)
    return {
        "conversation_id": conv.id,
        "reply": reply,
        "intent": intent.value if intent else None,
        "current_order_id": conv.current_order_id,
        "order": ctx.ui.get("order"),
        "tracking": ctx.ui.get("tracking"),
        "ticket": ctx.ui.get("ticket"),
        "pending_confirmation": ctx.ui.get("pending"),
        "escalated": "ticket" in ctx.ui,
    }


def handle_message(
    db: Session,
    customer: models.Customer,
    message: str,
    conversation_id: Optional[str] = None,
    order_id_hint: Optional[str] = None,
) -> dict:
    started = time.perf_counter()
    settings = get_settings()
    text = safety.sanitize_message(message)[: settings.max_message_length]

    if conversation_id:
        conv = crud.get_conversation(db, conversation_id, customer.id)
        if conv is None:
            raise ConversationNotFound()
    else:
        conv = crud.create_conversation(db, customer.id)

    ctx = ToolContext(
        db=db, customer_id=customer.id, customer_name=customer.name,
        conversation_id=conv.id, current_order_id=conv.current_order_id,
    )

    # 2. prompt-injection guard
    if safety.looks_like_injection(text):
        logger.warning("Possible prompt injection (customer=%s conv=%s)", customer.id, conv.id)
        return _finish(db, conv, ctx, text, INJECTION_REPLY, None)

    # 3. order id in the message (or the UI field); text wins over the hint
    candidate = safety.extract_order_id(text)
    if candidate is None and order_id_hint:
        candidate = safety.extract_order_id(order_id_hint) or safety.extract_order_id(f"ORD{order_id_hint}")
    if candidate:
        if not safety.is_valid_order_id(candidate):
            return _finish(db, conv, ctx, text, BAD_ORDER_ID_REPLY, None)
        ctx.current_order_id = candidate  # persisted only after a successful, owned lookup

    # 4. waiting for a YES/NO?
    pending = crud.get_active_pending(db, conv.id, settings.pending_action_ttl_minutes)
    if pending:
        if safety.is_confirmation(text):
            reply = _execute_pending(db, ctx, pending)
            return _finish(db, conv, ctx, text, reply, None)
        if safety.is_decline(text):
            crud.resolve_pending(db, pending, "DECLINED")
            reply = "No problem, I haven't made any changes. Is there anything else I can help you with?"
            return _finish(db, conv, ctx, text, reply, None)
        crud.resolve_pending(db, pending, "EXPIRED")  # customer moved on; never act on a stale yes

    # 5. intent + sentiment
    history = crud.recent_messages(db, conv.id, settings.history_window)
    result = classify_intent(text)
    llm = get_llm()
    if result.confidence < 0.6 and llm is not None:
        result = classify_with_llm(text, llm, result)
    if result.confidence < 0.6 and candidate:
        # e.g. the customer just typed "ORD1001": continue what they were asking about
        previous = crud.last_user_intent(db, conv.id, {i.value for i in ORDER_INTENTS})
        result = IntentResult(Intent(previous) if previous else Intent.ORDER_STATUS, 0.6, "context")
    ctx.intent = result.intent.value
    ctx.sentiment = detect_sentiment(text)

    # 6. agent
    try:
        reply = customer_agent.run(ctx, text, history, result.intent)
    except Exception:  # noqa: BLE001
        logger.exception("Agent failure")
        reply = FALLBACK_REPLY

    logger.info(
        "turn customer=%s conv=%s intent=%s sentiment=%s %.0fms",
        customer.id, conv.id, result.intent.value, ctx.sentiment,
        (time.perf_counter() - started) * 1000,
    )
    return _finish(db, conv, ctx, text, reply, result.intent)
