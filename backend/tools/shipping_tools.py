"""Shipment tracking and delivery-estimate tools (live data via the shipment API)."""
from typing import Optional

from backend.services import order_service
from backend.tools.base import ToolContext, make_tool
from backend.tools.order_tools import OrderIdInput


def track_shipment_impl(ctx: ToolContext, order_id: Optional[str] = None) -> dict:
    oid = ctx.resolve_order_id(order_id)
    data = order_service.track_shipment(ctx.db, ctx.customer_id, oid)
    ctx.remember_order(data["order_id"])
    ctx.ui["tracking"] = data
    return data


def get_delivery_estimate_impl(ctx: ToolContext, order_id: Optional[str] = None) -> dict:
    oid = ctx.resolve_order_id(order_id)
    data = order_service.get_delivery_estimate(ctx.db, ctx.customer_id, oid)
    ctx.remember_order(data["order_id"])
    return data


def make_shipping_tools(ctx: ToolContext) -> list:
    return [
        make_tool(ctx, "track_shipment",
                  "Get live shipment tracking: current status, latest scan, carrier, tracking "
                  "number, delay reason if any, and the estimated delivery window. Use for "
                  "'where is my order', 'why is it late', and delay questions.",
                  OrderIdInput, track_shipment_impl),
        make_tool(ctx, "get_delivery_estimate",
                  "Get the estimated delivery date/time window for an order and whether it is delayed.",
                  OrderIdInput, get_delivery_estimate_impl),
    ]
