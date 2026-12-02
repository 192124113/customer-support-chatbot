"""The 'external systems' (shipment carrier + payment gateway), simulated.

In a real company these would be separate services. We read them from the same
database but through their own sessions, and expose them either in-process or via
the /mock HTTP routes, so the chatbot code path is identical to production:
it only ever sees what the "API" returns.
"""
from typing import Optional

from sqlalchemy import select

from backend.database import models
from backend.database.connection import SessionLocal


def shipment_payload(order_id: str) -> Optional[dict]:
    with SessionLocal() as db:
        shipment = db.scalars(
            select(models.Shipment).where(models.Shipment.order_id == order_id)
        ).first()
        if shipment is None:
            return None
        return {
            "order_id": order_id,
            "carrier": shipment.carrier,
            "tracking_number": shipment.tracking_number,
            "status": shipment.status,
            "delay_reason": shipment.delay_reason,
            "events": [
                {
                    "timestamp": e.timestamp.isoformat(),
                    "location": e.location,
                    "description": e.description,
                }
                for e in shipment.events
            ],
        }


def payment_payload(order_id: str) -> Optional[dict]:
    with SessionLocal() as db:
        payment = db.scalars(
            select(models.Payment).where(models.Payment.order_id == order_id)
        ).first()
        if payment is None:
            return None
        return {
            "order_id": order_id,
            "status": payment.status,
            "method": payment.method,
            "amount": payment.amount,
            "paid_at": payment.paid_at.isoformat() if payment.paid_at else None,
            "failure_reason": payment.failure_reason,
        }
