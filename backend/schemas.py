"""Pydantic request/response models (this is the API validation layer)."""
from typing import Optional

from pydantic import BaseModel, Field, field_validator


class LoginRequest(BaseModel):
    email: str = Field(min_length=5, max_length=255)
    password: str = Field(min_length=1, max_length=128)


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    customer_id: str
    name: str


class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=1000)
    conversation_id: Optional[str] = Field(default=None, max_length=36)
    order_id: Optional[str] = Field(default=None, max_length=20, description="Optional order ID from the UI")

    @field_validator("message")
    @classmethod
    def not_blank(cls, v: str) -> str:
        if not v.strip():
            raise ValueError("message must not be blank")
        return v


class ChatResponse(BaseModel):
    conversation_id: str
    reply: str
    intent: Optional[str] = None
    current_order_id: Optional[str] = None
    order: Optional[dict] = None
    tracking: Optional[dict] = None
    ticket: Optional[dict] = None
    pending_confirmation: Optional[dict] = None
    escalated: bool = False


class EscalateRequest(BaseModel):
    issue: str = Field(min_length=3, max_length=500)
    order_id: Optional[str] = Field(default=None, max_length=20)
    conversation_id: Optional[str] = Field(default=None, max_length=36)


class SynthesizeRequest(BaseModel):
    text: str = Field(min_length=1, max_length=2000)
    voice: Optional[str] = Field(default=None, max_length=60, description="e.g. 'alloy' or an Edge voice name")
    language: str = Field(default="en", max_length=8)

    @field_validator("text")
    @classmethod
    def not_blank(cls, v: str) -> str:
        if not v.strip():
            raise ValueError("text must not be blank")
        return v


class TicketCreateRequest(BaseModel):
    issue: str = Field(min_length=3, max_length=500)
    order_id: Optional[str] = Field(default=None, max_length=20)
    conversation_id: Optional[str] = Field(default=None, max_length=36)
    callback_consent: bool = Field(
        default=False, description="True only if the customer agreed to be called back on their phone"
    )


class TicketEscalateRequest(BaseModel):
    priority: Optional[str] = Field(default=None, max_length=10, description="Raise priority: MEDIUM, HIGH or CRITICAL")


class CallNotifyRequest(BaseModel):
    ticket_id: str = Field(min_length=3, max_length=20)
    force: bool = Field(default=False, description="Ignore the no-repeat-calls interval")
