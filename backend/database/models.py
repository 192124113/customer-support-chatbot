"""Database tables (SQLAlchemy 2.0 style)."""
import uuid
from datetime import datetime
from typing import Optional

from sqlalchemy import Boolean, DateTime, Float, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from backend.database.connection import Base
from backend.timeutil import utcnow


def _uuid() -> str:
    return str(uuid.uuid4())


class Customer(Base):
    __tablename__ = "customers"

    id: Mapped[str] = mapped_column(String(20), primary_key=True)
    name: Mapped[str] = mapped_column(String(100))
    email: Mapped[str] = mapped_column(String(255), unique=True, index=True)
    phone: Mapped[Optional[str]] = mapped_column(String(30), default=None)
    password_hash: Mapped[str] = mapped_column(String(255))


class Order(Base):
    __tablename__ = "orders"

    id: Mapped[str] = mapped_column(String(20), primary_key=True)
    customer_id: Mapped[str] = mapped_column(ForeignKey("customers.id"), index=True)
    status: Mapped[str] = mapped_column(String(30))
    total_amount: Mapped[float] = mapped_column(Float)
    currency: Mapped[str] = mapped_column(String(3), default="INR")
    shipping_address: Mapped[str] = mapped_column(Text, default="")
    placed_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    est_delivery_start: Mapped[Optional[datetime]] = mapped_column(DateTime, default=None)
    est_delivery_end: Mapped[Optional[datetime]] = mapped_column(DateTime, default=None)
    delivered_at: Mapped[Optional[datetime]] = mapped_column(DateTime, default=None)
    cancelled_at: Mapped[Optional[datetime]] = mapped_column(DateTime, default=None)

    items: Mapped[list["OrderItem"]] = relationship(
        back_populates="order", cascade="all, delete-orphan"
    )
    payment: Mapped[Optional["Payment"]] = relationship(
        back_populates="order", uselist=False, cascade="all, delete-orphan"
    )
    shipment: Mapped[Optional["Shipment"]] = relationship(
        back_populates="order", uselist=False, cascade="all, delete-orphan"
    )


class OrderItem(Base):
    __tablename__ = "order_items"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    order_id: Mapped[str] = mapped_column(ForeignKey("orders.id"), index=True)
    product_name: Mapped[str] = mapped_column(String(200))
    quantity: Mapped[int] = mapped_column(Integer, default=1)
    unit_price: Mapped[float] = mapped_column(Float)

    order: Mapped["Order"] = relationship(back_populates="items")


class Payment(Base):
    __tablename__ = "payments"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    order_id: Mapped[str] = mapped_column(ForeignKey("orders.id"), unique=True)
    method: Mapped[str] = mapped_column(String(30))
    # PAID | PENDING | FAILED | REFUND_PENDING | REFUNDED
    status: Mapped[str] = mapped_column(String(20))
    amount: Mapped[float] = mapped_column(Float)
    paid_at: Mapped[Optional[datetime]] = mapped_column(DateTime, default=None)
    failure_reason: Mapped[Optional[str]] = mapped_column(String(255), default=None)

    order: Mapped["Order"] = relationship(back_populates="payment")


class Shipment(Base):
    __tablename__ = "shipments"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    order_id: Mapped[str] = mapped_column(ForeignKey("orders.id"), unique=True)
    carrier: Mapped[str] = mapped_column(String(60))
    tracking_number: Mapped[str] = mapped_column(String(60))
    status: Mapped[str] = mapped_column(String(30))
    delay_reason: Mapped[Optional[str]] = mapped_column(String(255), default=None)

    order: Mapped["Order"] = relationship(back_populates="shipment")
    events: Mapped[list["ShipmentEvent"]] = relationship(
        order_by="ShipmentEvent.timestamp", cascade="all, delete-orphan"
    )


class ShipmentEvent(Base):
    __tablename__ = "shipment_events"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    shipment_id: Mapped[int] = mapped_column(ForeignKey("shipments.id"), index=True)
    timestamp: Mapped[datetime] = mapped_column(DateTime)
    location: Mapped[str] = mapped_column(String(120))
    description: Mapped[str] = mapped_column(String(255))


class Conversation(Base):
    __tablename__ = "conversations"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    customer_id: Mapped[str] = mapped_column(ForeignKey("customers.id"), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    current_order_id: Mapped[Optional[str]] = mapped_column(String(20), default=None)

    messages: Mapped[list["Message"]] = relationship(
        order_by="Message.id", cascade="all, delete-orphan"
    )


class Message(Base):
    __tablename__ = "messages"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    conversation_id: Mapped[str] = mapped_column(ForeignKey("conversations.id"), index=True)
    role: Mapped[str] = mapped_column(String(12))  # user | assistant
    content: Mapped[str] = mapped_column(Text)
    intent: Mapped[Optional[str]] = mapped_column(String(40), default=None)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class PendingAction(Base):
    """A sensitive action waiting for the customer's explicit YES."""

    __tablename__ = "pending_actions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    conversation_id: Mapped[str] = mapped_column(ForeignKey("conversations.id"), index=True)
    customer_id: Mapped[str] = mapped_column(ForeignKey("customers.id"))
    action_type: Mapped[str] = mapped_column(String(30))  # CANCEL_ORDER | REFUND | RETURN
    order_id: Mapped[str] = mapped_column(String(20))
    reason: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(15), default="PENDING")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class RefundRequest(Base):
    __tablename__ = "refund_requests"

    id: Mapped[str] = mapped_column(String(20), primary_key=True)
    order_id: Mapped[str] = mapped_column(ForeignKey("orders.id"), index=True)
    customer_id: Mapped[str] = mapped_column(ForeignKey("customers.id"))
    amount: Mapped[float] = mapped_column(Float)
    reason: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(20), default="INITIATED")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class ReturnRequest(Base):
    __tablename__ = "return_requests"

    id: Mapped[str] = mapped_column(String(20), primary_key=True)
    order_id: Mapped[str] = mapped_column(ForeignKey("orders.id"), index=True)
    customer_id: Mapped[str] = mapped_column(ForeignKey("customers.id"))
    reason: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(20), default="REQUESTED")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class SupportTicket(Base):
    __tablename__ = "support_tickets"

    id: Mapped[str] = mapped_column(String(20), primary_key=True)
    customer_id: Mapped[str] = mapped_column(ForeignKey("customers.id"), index=True)
    conversation_id: Mapped[Optional[str]] = mapped_column(String(36), default=None)
    order_id: Mapped[Optional[str]] = mapped_column(String(20), default=None)
    issue: Mapped[str] = mapped_column(Text)
    summary: Mapped[str] = mapped_column(Text)
    priority: Mapped[str] = mapped_column(String(10), default="MEDIUM")  # LOW|MEDIUM|HIGH|CRITICAL
    status: Mapped[str] = mapped_column(String(15), default="OPEN")  # OPEN|RESOLVED
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    # --- added for escalation / calling (all nullable so old databases can be upgraded in place) ---
    category: Mapped[Optional[str]] = mapped_column(String(30), default=None)
    customer_email: Mapped[Optional[str]] = mapped_column(String(255), default=None)
    customer_phone: Mapped[Optional[str]] = mapped_column(String(30), default=None)  # only with consent
    callback_consent: Mapped[Optional[bool]] = mapped_column(Boolean, default=False)
    call_status: Mapped[Optional[str]] = mapped_column(String(25), default="NOT_REQUIRED")
    last_call_at: Mapped[Optional[datetime]] = mapped_column(DateTime, default=None)
    escalated_at: Mapped[Optional[datetime]] = mapped_column(DateTime, default=None)
    escalation_count: Mapped[Optional[int]] = mapped_column(Integer, default=0)
    resolved_at: Mapped[Optional[datetime]] = mapped_column(DateTime, default=None)
    assigned_agent_id: Mapped[Optional[str]] = mapped_column(String(20), default=None)


class SupportAgent(Base):
    """Staff who work tickets. Role 'agent' or 'admin'."""

    __tablename__ = "support_agents"

    id: Mapped[str] = mapped_column(String(20), primary_key=True)
    name: Mapped[str] = mapped_column(String(100))
    email: Mapped[str] = mapped_column(String(255), unique=True, index=True)
    phone: Mapped[Optional[str]] = mapped_column(String(30), default=None)
    role: Mapped[str] = mapped_column(String(10), default="agent")
    password_hash: Mapped[str] = mapped_column(String(255))
    active: Mapped[bool] = mapped_column(Boolean, default=True)


class CallNotification(Base):
    """One notification to the support team about a ticket (a phone call, or a fallback)."""

    __tablename__ = "call_notifications"

    id: Mapped[str] = mapped_column(String(20), primary_key=True)
    ticket_id: Mapped[str] = mapped_column(ForeignKey("support_tickets.id"), index=True)
    channel: Mapped[str] = mapped_column(String(10), default="CALL")  # CALL | DASHBOARD | EMAIL
    provider: Mapped[str] = mapped_column(String(20), default="log")
    # QUEUED|INITIATED|COMPLETED|FAILED|NO_ANSWER|BUSY|SKIPPED|DELIVERED|CANCELLED
    status: Mapped[str] = mapped_column(String(15), default="QUEUED")
    idempotency_key: Mapped[str] = mapped_column(String(60), unique=True)
    attempt_count: Mapped[int] = mapped_column(Integer, default=0)
    max_attempts: Mapped[int] = mapped_column(Integer, default=3)
    provider_call_sid: Mapped[Optional[str]] = mapped_column(String(60), default=None)
    to_masked: Mapped[Optional[str]] = mapped_column(String(30), default=None)
    script: Mapped[str] = mapped_column(Text, default="")
    last_error: Mapped[Optional[str]] = mapped_column(String(255), default=None)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    completed_at: Mapped[Optional[datetime]] = mapped_column(DateTime, default=None)


class CallLog(Base):
    """Append-only history of what happened to a notification."""

    __tablename__ = "call_logs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    notification_id: Mapped[str] = mapped_column(ForeignKey("call_notifications.id"), index=True)
    event: Mapped[str] = mapped_column(String(30))
    status: Mapped[Optional[str]] = mapped_column(String(20), default=None)
    detail: Mapped[Optional[str]] = mapped_column(String(300), default=None)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class AudioFile(Base):
    """Generated speech. Served only to its owner through an authenticated endpoint."""

    __tablename__ = "audio_files"

    token: Mapped[str] = mapped_column(String(64), primary_key=True)
    customer_id: Mapped[str] = mapped_column(ForeignKey("customers.id"), index=True)
    path: Mapped[str] = mapped_column(String(300))
    content_hash: Mapped[str] = mapped_column(String(64), index=True)
    fmt: Mapped[str] = mapped_column(String(8), default="mp3")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    expires_at: Mapped[datetime] = mapped_column(DateTime)
