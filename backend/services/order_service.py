"""Business logic for orders, payments, shipments, cancellations, refunds and returns.

Security model: every public function takes the *authenticated* customer_id and
looks orders up with it in the WHERE clause. "Not yours" and "doesn't exist" are
deliberately indistinguishable (same ORDER_NOT_FOUND error) so order ids can't be
probed. Sensitive actions re-check eligibility at execution time.
"""
import functools
import logging
import re
import uuid
from datetime import timedelta
from typing import Optional

from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from backend.database import crud, models
from backend.services import external_apis
from backend.services.formatting import format_eta, format_money, status_label
from backend.timeutil import utcnow

logger = logging.getLogger("support-bot.orders")

CANCELLABLE = {"PAYMENT_PENDING", "PLACED", "PROCESSING"}
SHIPPED_STATES = {"SHIPPED", "IN_TRANSIT", "OUT_FOR_DELIVERY"}
CLOSED_STATES = {"DELIVERED", "CANCELLED", "RETURN_REQUESTED"}
RETURN_WINDOW_DAYS = 7


class OrderError(Exception):
    """A problem we can explain to the customer in plain language."""

    def __init__(self, code: str, message: str, http_status: int = 400):
        super().__init__(message)
        self.code = code
        self.message = message
        self.http_status = http_status


def db_guard(fn):
    """Turns database exceptions into a friendly OrderError (and rolls back)."""

    @functools.wraps(fn)
    def wrapper(db: Session, *args, **kwargs):
        try:
            return fn(db, *args, **kwargs)
        except SQLAlchemyError as exc:
            db.rollback()
            logger.exception("Database error in %s", fn.__name__)
            raise OrderError(
                "DATABASE_ERROR",
                "Something went wrong on our side while handling that. Please try again in a moment.",
                500,
            ) from exc

    return wrapper


# --- helpers ----------------------------------------------------------------
def normalize_order_id(raw: str) -> str:
    cleaned = re.sub(r"[\s\-_]", "", (raw or "")).upper()
    if not re.fullmatch(r"ORD\d{4,8}", cleaned):
        raise OrderError(
            "INVALID_ORDER_ID",
            "That doesn't look like a valid order ID. Order IDs look like ORD1001.",
            422,
        )
    return cleaned


def _owned_order(db: Session, customer_id: str, order_id: str) -> models.Order:
    oid = normalize_order_id(order_id)
    order = crud.get_order_owned(db, oid, customer_id)
    if order is None:
        raise OrderError(
            "ORDER_NOT_FOUND",
            "I couldn't find that order on your account. Please double-check the order ID.",
            404,
        )
    return order


def _new_id(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:8].upper()}"


def _upstream(fn, order_id: str) -> dict:
    """Calls an external API; maps failures to a customer-safe OrderError.
    UPSTREAM_NOT_FOUND is re-raised so the caller can treat it as 'no record'."""
    try:
        return fn(order_id)
    except external_apis.ExternalAPIError as exc:
        if exc.code == "UPSTREAM_NOT_FOUND":
            raise
        logger.error("Upstream failure (%s) for %s", exc.code, order_id)
        raise OrderError(
            "SERVICE_UNAVAILABLE",
            "I'm having trouble reaching our systems right now, so I can't give you reliable "
            "information. Please try again in a few minutes, or I can connect you to a human agent.",
            503,
        ) from exc


def _is_delayed(order: models.Order) -> bool:
    return bool(
        order.status not in CLOSED_STATES
        and order.est_delivery_end
        and order.est_delivery_end < utcnow()
    )


def _items_text(order: models.Order) -> str:
    return ", ".join(f"{i.quantity} x {i.product_name}" for i in order.items)


def _iso(dt) -> Optional[str]:
    return dt.isoformat() if dt else None


# --- read operations ----------------------------------------------------------
@db_guard
def list_orders(db: Session, customer_id: str) -> list[dict]:
    return [
        {
            "order_id": o.id,
            "status": o.status,
            "status_label": status_label(o.status),
            "total_display": format_money(o.total_amount, o.currency),
            "placed_at": _iso(o.placed_at),
            "items": _items_text(o),
        }
        for o in crud.list_orders(db, customer_id)
    ]


def order_summary(order: models.Order) -> dict:
    return {
        "order_id": order.id,
        "status": order.status,
        "status_label": status_label(order.status),
        "placed_at": _iso(order.placed_at),
        "total_amount": order.total_amount,
        "currency": order.currency,
        "total_display": format_money(order.total_amount, order.currency),
        "items": [
            {"name": i.product_name, "quantity": i.quantity, "unit_price": i.unit_price}
            for i in order.items
        ],
        "shipping_address": order.shipping_address,
        "payment_status": order.payment.status if order.payment else None,
        "estimated_delivery": None
        if order.status in CLOSED_STATES
        else format_eta(order.est_delivery_start, order.est_delivery_end),
        "delivered_at": _iso(order.delivered_at),
    }


@db_guard
def get_order_details(db: Session, customer_id: str, order_id: str) -> dict:
    return order_summary(_owned_order(db, customer_id, order_id))


@db_guard
def get_payment_status(db: Session, customer_id: str, order_id: str) -> dict:
    order = _owned_order(db, customer_id, order_id)
    try:
        pay = _upstream(external_apis.fetch_payment, order.id)
    except external_apis.ExternalAPIError:
        return {"order_id": order.id, "payment_status": "UNKNOWN",
                "message": "No payment record exists for this order."}
    return {
        "order_id": order.id,
        "payment_status": pay["status"],
        "method": pay["method"],
        "amount": pay["amount"],
        "amount_display": format_money(pay["amount"], order.currency),
        "paid_at": pay["paid_at"],
        "failure_reason": pay["failure_reason"],
    }


@db_guard
def track_shipment(db: Session, customer_id: str, order_id: str) -> dict:
    order = _owned_order(db, customer_id, order_id)
    result = {
        "order_id": order.id,
        "order_status": order.status,
        "order_status_label": status_label(order.status),
        "estimated_delivery_start": _iso(order.est_delivery_start),
        "estimated_delivery_end": _iso(order.est_delivery_end),
        "eta_text": None if order.status in CLOSED_STATES
        else format_eta(order.est_delivery_start, order.est_delivery_end),
        "delivered_at": _iso(order.delivered_at),
        "is_delayed": _is_delayed(order),
    }
    try:
        ship = _upstream(external_apis.fetch_shipment, order.id)
    except external_apis.ExternalAPIError:  # no shipment record yet
        result.update(
            shipment_status="NOT_SHIPPED_YET", carrier=None, tracking_number=None,
            delay_reason=None, last_event=None, events=[],
            note="This order hasn't shipped yet, so there is no tracking information.",
        )
        return result
    events = ship["events"]
    result.update(
        shipment_status=ship["status"],
        carrier=ship["carrier"],
        tracking_number=ship["tracking_number"],
        delay_reason=ship["delay_reason"],
        events=events,
        last_event=events[-1] if events else None,
    )
    if ship["delay_reason"] and order.status not in CLOSED_STATES:
        result["is_delayed"] = True
    return result


@db_guard
def get_delivery_estimate(db: Session, customer_id: str, order_id: str) -> dict:
    order = _owned_order(db, customer_id, order_id)
    return {
        "order_id": order.id,
        "order_status": order.status,
        "order_status_label": status_label(order.status),
        "eta_text": None if order.status in CLOSED_STATES
        else format_eta(order.est_delivery_start, order.est_delivery_end),
        "estimated_delivery_start": _iso(order.est_delivery_start),
        "estimated_delivery_end": _iso(order.est_delivery_end),
        "is_delayed": _is_delayed(order),
        "delivered_at": _iso(order.delivered_at),
    }


# --- eligibility checks (no side effects) --------------------------------------
@db_guard
def check_cancellation(db: Session, customer_id: str, order_id: str) -> dict:
    order = _owned_order(db, customer_id, order_id)
    base = {"order_id": order.id, "items": _items_text(order), "amount": order.total_amount}
    if order.status in CANCELLABLE:
        return {**base, "eligible": True, "reason": ""}
    if order.status == "CANCELLED":
        reason = "This order has already been cancelled."
    elif order.status == "DELIVERED":
        reason = ("This order has already been delivered, so it can't be cancelled. "
                  "If there's a problem with it, I can help you with a return.")
    elif order.status == "RETURN_REQUESTED":
        reason = "A return is already in progress for this order, so it can't be cancelled."
    else:
        reason = ("This order has already shipped, so it can no longer be cancelled. "
                  "Once it's delivered you can request a return if needed.")
    return {**base, "eligible": False, "reason": reason}


@db_guard
def check_return(db: Session, customer_id: str, order_id: str) -> dict:
    order = _owned_order(db, customer_id, order_id)
    base = {"order_id": order.id, "items": _items_text(order), "amount": order.total_amount}
    if order.status == "RETURN_REQUESTED":
        return {**base, "eligible": False, "reason": "A return has already been requested for this order."}
    if order.status != "DELIVERED" or not order.delivered_at:
        return {**base, "eligible": False,
                "reason": "A return can only be requested after the order has been delivered."}
    if order.delivered_at < utcnow() - timedelta(days=RETURN_WINDOW_DAYS):
        return {**base, "eligible": False,
                "reason": f"The {RETURN_WINDOW_DAYS}-day return window for this order has ended."}
    return {**base, "eligible": True, "reason": ""}


@db_guard
def check_refund(db: Session, customer_id: str, order_id: str) -> dict:
    order = _owned_order(db, customer_id, order_id)
    pay = order.payment
    base = {"order_id": order.id, "items": _items_text(order), "amount": order.total_amount}
    if pay is None or pay.status in {"REFUND_PENDING", "REFUNDED"}:
        return {**base, "eligible": False,
                "reason": "A refund has already been initiated for this order."
                if pay else "There's no payment on record for this order."}
    if pay.status != "PAID":
        return {**base, "eligible": False,
                "reason": "No payment has been collected for this order, so there's nothing to refund."}
    delivered_recently = bool(
        order.delivered_at and order.delivered_at >= utcnow() - timedelta(days=RETURN_WINDOW_DAYS)
    )
    if order.status in {"CANCELLED", "RETURN_REQUESTED"} or (order.status == "DELIVERED" and delivered_recently):
        return {**base, "eligible": True, "reason": ""}
    if order.status == "DELIVERED":
        return {**base, "eligible": False,
                "reason": f"This order was delivered more than {RETURN_WINDOW_DAYS} days ago, "
                          "so it's outside the refund window."}
    return {**base, "eligible": False,
            "reason": "This order hasn't been delivered yet. You can cancel it before it ships, "
                      "or request a return/refund after delivery."}


# --- executed actions (called only after the customer confirmed) ----------------
@db_guard
def execute_cancellation(db: Session, customer_id: str, order_id: str, reason: str = "") -> dict:
    check = check_cancellation(db, customer_id, order_id)
    if not check["eligible"]:
        raise OrderError("NOT_ELIGIBLE", check["reason"], 409)
    order = _owned_order(db, customer_id, order_id)
    order.status = "CANCELLED"
    order.cancelled_at = utcnow()
    refund = None
    if order.payment and order.payment.status == "PAID":
        order.payment.status = "REFUND_PENDING"
        rr = models.RefundRequest(
            id=_new_id("RFD"), order_id=order.id, customer_id=customer_id,
            amount=order.payment.amount, reason=reason or "Order cancelled by customer",
        )
        db.add(rr)
        refund = {"refund_id": rr.id, "amount": rr.amount,
                  "amount_display": format_money(rr.amount, order.currency)}
    db.commit()
    return {"order_id": order.id, "status": "CANCELLED", "refund": refund}


@db_guard
def execute_refund(db: Session, customer_id: str, order_id: str, reason: str = "") -> dict:
    check = check_refund(db, customer_id, order_id)
    if not check["eligible"]:
        raise OrderError("NOT_ELIGIBLE", check["reason"], 409)
    order = _owned_order(db, customer_id, order_id)
    order.payment.status = "REFUND_PENDING"
    rr = models.RefundRequest(
        id=_new_id("RFD"), order_id=order.id, customer_id=customer_id,
        amount=order.payment.amount, reason=reason or "Refund requested by customer",
    )
    db.add(rr)
    db.commit()
    return {"order_id": order.id, "refund_id": rr.id,
            "amount_display": format_money(rr.amount, order.currency)}


@db_guard
def execute_return(db: Session, customer_id: str, order_id: str, reason: str = "") -> dict:
    check = check_return(db, customer_id, order_id)
    if not check["eligible"]:
        raise OrderError("NOT_ELIGIBLE", check["reason"], 409)
    order = _owned_order(db, customer_id, order_id)
    order.status = "RETURN_REQUESTED"
    rr = models.ReturnRequest(
        id=_new_id("RET"), order_id=order.id, customer_id=customer_id,
        reason=reason or "Return requested by customer",
    )
    db.add(rr)
    db.commit()
    return {"order_id": order.id, "return_id": rr.id}
