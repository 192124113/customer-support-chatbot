"""Order lookup and order-changing tools.

cancel_order / initiate_refund / create_return_request do NOT perform the action.
They validate eligibility and register a PendingAction. The action runs only when the
customer's next message is an explicit YES (detected in code by chat_service), so the
LLM can never confirm on the customer's behalf.
"""
from typing import Optional

from pydantic import BaseModel, Field

from backend.database import crud
from backend.services import order_service
from backend.services.formatting import format_money
from backend.tools.base import ToolContext, make_tool


class OrderIdInput(BaseModel):
    order_id: Optional[str] = Field(
        default=None,
        description="Order ID such as ORD1001. Omit to use the order already being discussed.",
    )


class OrderActionInput(OrderIdInput):
    reason: str = Field(default="", description="The customer's reason, in their own words.")


def get_order_details_impl(ctx: ToolContext, order_id: Optional[str] = None) -> dict:
    oid = ctx.resolve_order_id(order_id)
    data = order_service.get_order_details(ctx.db, ctx.customer_id, oid)
    ctx.remember_order(data["order_id"])
    ctx.ui["order"] = data
    return data


def _request_confirmation(
    ctx: ToolContext, action_type: str, order_id: Optional[str], reason: str,
    check_fn, summary: str,
) -> dict:
    oid = ctx.resolve_order_id(order_id)
    check = check_fn(ctx.db, ctx.customer_id, oid)
    ctx.remember_order(check["order_id"])
    if not check["eligible"]:
        return {"status": "NOT_ELIGIBLE", "order_id": check["order_id"], "message": check["reason"]}
    crud.create_pending(
        ctx.db, ctx.conversation_id, ctx.customer_id, action_type, check["order_id"], reason
    )
    amount = format_money(check["amount"])
    ctx.ui["pending"] = {
        "action": action_type, "order_id": check["order_id"],
        "description": f"{summary} (order {check['order_id']}: {check['items']}, {amount})",
    }
    return {
        "status": "AWAITING_CONFIRMATION",
        "order_id": check["order_id"],
        "items": check["items"],
        "amount": amount,
        "message": (
            f"NOT DONE YET. Ask the customer to reply YES to confirm: {summary} for order "
            f"{check['order_id']} ({check['items']}, {amount}), or NO to keep things as they are."
        ),
    }


def cancel_order_impl(ctx: ToolContext, order_id: Optional[str] = None, reason: str = "") -> dict:
    return _request_confirmation(
        ctx, "CANCEL_ORDER", order_id, reason, order_service.check_cancellation, "cancel the order")


def initiate_refund_impl(ctx: ToolContext, order_id: Optional[str] = None, reason: str = "") -> dict:
    return _request_confirmation(
        ctx, "REFUND", order_id, reason, order_service.check_refund, "start a refund")


def create_return_request_impl(ctx: ToolContext, order_id: Optional[str] = None, reason: str = "") -> dict:
    return _request_confirmation(
        ctx, "RETURN", order_id, reason, order_service.check_return, "create a return request")


def make_order_tools(ctx: ToolContext) -> list:
    return [
        make_tool(ctx, "get_order_details",
                  "Get the customer's order: items, total, status, payment status, address. "
                  "Use for questions about what is in an order or its overall state.",
                  OrderIdInput, get_order_details_impl),
        make_tool(ctx, "cancel_order",
                  "Request cancellation of an order. Checks eligibility and asks the customer to "
                  "confirm; it does NOT cancel by itself.",
                  OrderActionInput, cancel_order_impl),
        make_tool(ctx, "initiate_refund",
                  "Request a refund for an order. Checks eligibility and asks the customer to "
                  "confirm; it does NOT refund by itself.",
                  OrderActionInput, initiate_refund_impl),
        make_tool(ctx, "create_return_request",
                  "Request a return/replacement (also for damaged or wrong items). Checks "
                  "eligibility and asks the customer to confirm; it does NOT create the return by itself.",
                  OrderActionInput, create_return_request_impl),
    ]
