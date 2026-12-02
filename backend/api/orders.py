"""Order endpoints. Every route is scoped to the authenticated customer."""
from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from backend.api.deps import get_current_customer
from backend.database import models
from backend.database.connection import get_db
from backend.services import order_service

router = APIRouter(prefix="/orders", tags=["orders"])


@router.get("")
def my_orders(customer: models.Customer = Depends(get_current_customer), db: Session = Depends(get_db)):
    return order_service.list_orders(db, customer.id)


@router.get("/{order_id}")
def order_details(order_id: str, customer: models.Customer = Depends(get_current_customer),
                  db: Session = Depends(get_db)):
    return order_service.get_order_details(db, customer.id, order_id)


@router.get("/{order_id}/tracking")
def order_tracking(order_id: str, customer: models.Customer = Depends(get_current_customer),
                   db: Session = Depends(get_db)):
    return order_service.track_shipment(db, customer.id, order_id)


@router.get("/{order_id}/payment")
def order_payment(order_id: str, customer: models.Customer = Depends(get_current_customer),
                  db: Session = Depends(get_db)):
    return order_service.get_payment_status(db, customer.id, order_id)


@router.get("/{order_id}/delivery-estimate")
def order_estimate(order_id: str, customer: models.Customer = Depends(get_current_customer),
                   db: Session = Depends(get_db)):
    return order_service.get_delivery_estimate(db, customer.id, order_id)
