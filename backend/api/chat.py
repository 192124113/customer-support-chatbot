"""Chat endpoints."""
from fastapi import APIRouter, Depends, HTTPException, Response
from sqlalchemy.orm import Session

from backend.api.deps import chat_rate_limit, get_current_customer
from backend.database import crud, models
from backend.database.connection import get_db
from backend.schemas import ChatRequest, ChatResponse
from backend.services import chat_service

router = APIRouter(prefix="/chat", tags=["chat"])

_NOT_FOUND = {"code": "CONVERSATION_NOT_FOUND", "message": "That conversation doesn't exist."}


@router.post("", response_model=ChatResponse)
def chat(
    body: ChatRequest,
    customer: models.Customer = Depends(chat_rate_limit),
    db: Session = Depends(get_db),
):
    try:
        return chat_service.handle_message(
            db, customer, body.message, body.conversation_id, body.order_id
        )
    except chat_service.ConversationNotFound:
        raise HTTPException(status_code=404, detail=_NOT_FOUND)


@router.get("/{conversation_id}/history")
def history(
    conversation_id: str,
    customer: models.Customer = Depends(get_current_customer),
    db: Session = Depends(get_db),
):
    conv = crud.get_conversation(db, conversation_id, customer.id)
    if conv is None:
        raise HTTPException(status_code=404, detail=_NOT_FOUND)
    return {
        "conversation_id": conv.id,
        "current_order_id": conv.current_order_id,
        "messages": [
            {"role": m.role, "content": m.content, "intent": m.intent,
             "created_at": m.created_at.isoformat()}
            for m in conv.messages
        ],
    }


@router.delete("/{conversation_id}", status_code=204)
def clear(
    conversation_id: str,
    customer: models.Customer = Depends(get_current_customer),
    db: Session = Depends(get_db),
):
    conv = crud.get_conversation(db, conversation_id, customer.id)
    if conv is None:
        raise HTTPException(status_code=404, detail=_NOT_FOUND)
    crud.delete_conversation(db, conv)
    return Response(status_code=204)
