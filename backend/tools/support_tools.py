"""Knowledge-base (RAG) search and human escalation tools."""
from typing import Optional

from pydantic import BaseModel, Field

from backend.rag import retriever
from backend.services import support_service
from backend.tools.base import ToolContext, make_tool


class FaqInput(BaseModel):
    query: str = Field(description="The customer's policy/FAQ question, rephrased as a short search query.")


class EscalateInput(BaseModel):
    issue: str = Field(description="One or two sentences describing the unresolved problem.")
    order_id: Optional[str] = Field(default=None, description="Related order ID, if any.")
    priority: str = Field(default="MEDIUM", description="LOW, MEDIUM or HIGH. Use HIGH for damaged/missing items or very upset customers.")


def search_customer_faq_impl(ctx: ToolContext, query: str) -> dict:
    hits = retriever.search_policies(query, k=4)
    return {
        "results": [{"source": h["source"], "text": h["text"]} for h in hits],
        "instruction": "Answer ONLY from these passages. If they don't cover the question, say so and offer a human agent.",
    }


def escalate_to_human_impl(
    ctx: ToolContext, issue: str, order_id: Optional[str] = None, priority: str = "MEDIUM"
) -> dict:
    priority = priority.upper() if priority.upper() in {"LOW", "MEDIUM", "HIGH"} else "MEDIUM"
    oid = order_id or ctx.current_order_id
    ticket = support_service.create_escalation(
        ctx.db, ctx.customer_id, ctx.customer_name, ctx.conversation_id, issue, oid, priority,
        intent=ctx.intent, sentiment=ctx.sentiment,
    )
    ctx.ui["ticket"] = ticket
    return ticket


def make_support_tools(ctx: ToolContext) -> list:
    return [
        make_tool(ctx, "search_customer_faq",
                  "Search company policies and FAQs (shipping, refunds, returns, cancellations, "
                  "payments, warranty, support hours). Use for ANY policy or general question.",
                  FaqInput, search_customer_faq_impl),
        make_tool(ctx, "escalate_to_human",
                  "Create a support ticket and hand the conversation to a human agent. Use when "
                  "the customer asks for a human, is very upset, or you cannot resolve the issue.",
                  EscalateInput, escalate_to_human_impl),
    ]
