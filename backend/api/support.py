"""Support-ticket endpoints."""
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from backend.api.deps import chat_rate_limit, get_current_customer
from backend.database import crud, models
from backend.database.connection import get_db
from backend.schemas import EscalateRequest
from backend.services import order_service, support_service

router = APIRouter(prefix="/support", tags=["support"])


@router.get("/tickets")
def my_tickets(customer: models.Customer = Depends(get_current_customer), db: Session = Depends(get_db)):
    return [support_service.ticket_dict(t) for t in crud.list_tickets(db, customer.id)]


@router.get("/tickets/{ticket_id}")
def ticket(ticket_id: str, customer: models.Customer = Depends(get_current_customer),
           db: Session = Depends(get_db)):
    t = crud.get_ticket(db, ticket_id, customer.id)
    if t is None:
        raise HTTPException(status_code=404, detail={"code": "TICKET_NOT_FOUND", "message": "Ticket not found."})
    return support_service.ticket_dict(t)


@router.post("/escalate", status_code=201)
def escalate(body: EscalateRequest, customer: models.Customer = Depends(chat_rate_limit),
             db: Session = Depends(get_db)):
    order_id = None
    if body.order_id:
        # validates format AND ownership before the id is stored on a ticket
        order_id = order_service.get_order_details(db, customer.id, body.order_id)["order_id"]
    if body.conversation_id and crud.get_conversation(db, body.conversation_id, customer.id) is None:
        raise HTTPException(status_code=404, detail={"code": "CONVERSATION_NOT_FOUND",
                                                     "message": "That conversation doesn't exist."})
    return support_service.create_escalation(
        db, customer.id, customer.name, body.conversation_id, body.issue, order_id)
