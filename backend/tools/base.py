"""Shared plumbing for tools.

ToolContext carries everything a tool needs that must NOT come from the LLM:
the DB session, the authenticated customer id and the conversation id. Tools are
built per request (closures over a ToolContext), so the model can only ever act on
behalf of the logged-in customer, no matter what it is told in the chat.
"""
import json
import logging
from dataclasses import dataclass, field
from typing import Any, Callable, Optional

from langchain_core.tools import StructuredTool
from pydantic import BaseModel
from sqlalchemy.orm import Session

from backend.database import crud
from backend.services.order_service import OrderError

logger = logging.getLogger("support-bot.tools")


@dataclass
class ToolContext:
    db: Session
    customer_id: str
    customer_name: str
    conversation_id: str
    current_order_id: Optional[str] = None
    intent: Optional[str] = None
    sentiment: str = "neutral"
    ui: dict = field(default_factory=dict)  # data handed back to the frontend

    def resolve_order_id(self, order_id: Optional[str]) -> str:
        oid = (order_id or "").strip() or self.current_order_id
        if not oid:
            raise OrderError("ORDER_ID_REQUIRED", "Could you please share your order ID?", 400)
        return oid

    def remember_order(self, order_id: str) -> None:
        """Called after an order was successfully looked up for THIS customer."""
        self.current_order_id = order_id
        conv = crud.get_conversation(self.db, self.conversation_id, self.customer_id)
        if conv:
            crud.set_current_order(self.db, conv, order_id)


def safe_call(fn: Callable[[], dict]) -> dict:
    """Runs a tool body; never raises. Errors come back as {'error', 'message'}."""
    try:
        return fn()
    except OrderError as exc:
        return {"error": exc.code, "message": exc.message}
    except Exception:  # noqa: BLE001
        logger.exception("Unexpected tool failure")
        return {
            "error": "INTERNAL_ERROR",
            "message": "I couldn't retrieve that information right now. Please try again shortly.",
        }


def make_tool(
    ctx: ToolContext, name: str, description: str,
    schema: type[BaseModel], impl: Callable[..., dict],
) -> StructuredTool:
    """Wraps impl(ctx, **args) as a LangChain tool with a typed input schema and JSON output."""

    def _run(**kwargs: Any) -> str:
        return json.dumps(safe_call(lambda: impl(ctx, **kwargs)), default=str)

    return StructuredTool.from_function(
        func=_run, name=name, description=description, args_schema=schema,
    )
