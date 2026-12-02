"""Loads demo customers/orders from data/sample_orders/orders.json.

Dates in the JSON are offsets (hours) from "now" so the demo always looks fresh.

    python -m backend.database.seed      # wipes the DB and re-seeds it
"""
import json
import logging
from datetime import timedelta
from pathlib import Path

from backend.config import get_settings
from backend.database import models
from backend.database.connection import Base, SessionLocal, engine
from backend.security import hash_password
from backend.timeutil import utcnow

logger = logging.getLogger("support-bot.seed")
DATA_FILE = Path(__file__).resolve().parents[1] / "data" / "sample_orders" / "orders.json"


def _ago(now, hours):
    return None if hours is None else now - timedelta(hours=hours)


def _in(now, hours):
    return None if hours is None else now + timedelta(hours=hours)


def seed_agents(db) -> bool:
    """Make sure one demo support agent exists (also on databases created before agents existed)."""
    if db.query(models.SupportAgent).count() > 0:
        return False
    s = get_settings()
    db.add(models.SupportAgent(
        id="AGT001", name="Support Agent", email=s.seed_agent_email.lower(), role="admin",
        password_hash=hash_password(s.seed_agent_password),
    ))
    db.commit()
    return True


def seed_database(db) -> bool:
    """Insert demo data if the DB is empty. Returns True if anything was inserted."""
    seed_agents(db)
    if db.query(models.Customer).count() > 0:
        return False
    data = json.loads(DATA_FILE.read_text(encoding="utf-8"))
    now = utcnow()

    for c in data["customers"]:
        db.add(models.Customer(
            id=c["id"], name=c["name"], email=c["email"].lower(), phone=c.get("phone"),
            password_hash=hash_password(c["password"]),
        ))
    db.flush()

    for o in data["orders"]:
        order = models.Order(
            id=o["id"], customer_id=o["customer_id"], status=o["status"],
            total_amount=o["total_amount"], currency="INR", shipping_address=o["address"],
            placed_at=_ago(now, o["placed_hours_ago"]),
            est_delivery_start=_in(now, o.get("eta_start_in_hours")),
            est_delivery_end=_in(now, o.get("eta_end_in_hours")),
            delivered_at=_ago(now, o.get("delivered_hours_ago")),
        )
        for it in o["items"]:
            order.items.append(models.OrderItem(
                product_name=it["name"], quantity=it["qty"], unit_price=it["price"]))
        p = o.get("payment")
        if p:
            order.payment = models.Payment(
                method=p["method"], status=p["status"], amount=o["total_amount"],
                paid_at=_ago(now, p.get("paid_hours_ago")), failure_reason=p.get("failure_reason"))
        s = o.get("shipment")
        if s:
            shipment = models.Shipment(
                carrier=s["carrier"], tracking_number=s["tracking_number"],
                status=s["status"], delay_reason=s.get("delay_reason"))
            for e in s["events"]:
                shipment.events.append(models.ShipmentEvent(
                    timestamp=_ago(now, e["hours_ago"]), location=e["location"],
                    description=e["description"]))
            order.shipment = shipment
        db.add(order)

    db.commit()
    logger.info("Seeded demo data")
    return True


def seed_if_empty() -> bool:
    with SessionLocal() as db:
        return seed_database(db)  # seeds the agent first, so older databases get one too


def reset_and_seed() -> None:
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    seed_if_empty()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    reset_and_seed()
    print("Database reset and seeded. Customer login: priya@example.com / password123")
