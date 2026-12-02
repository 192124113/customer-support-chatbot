"""Payment status tool (live data via the payment API)."""
from typing import Optional

from backend.services import order_service
from backend.tools.base import ToolContext, make_tool
from backend.tools.order_tools import OrderIdInput


def check_payment_status_impl(ctx: ToolContext, order_id: Optional[str] = None) -> dict:
    oid = ctx.resolve_order_id(order_id)
    data = order_service.get_payment_status(ctx.db, ctx.customer_id, oid)
    ctx.remember_order(data["order_id"])
    return data


def make_payment_tools(ctx: ToolContext) -> list:
    return [
        make_tool(ctx, "check_payment_status",
                  "Check the payment status of an order (PAID, PENDING, FAILED, REFUND_PENDING, "
                  "REFUNDED), the method, the amount and any failure reason.",
                  OrderIdInput, check_payment_status_impl),
    ]
