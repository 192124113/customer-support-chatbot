"""Intent classification and sentiment detection.

Two layers:
  1. Rule-based keyword matcher (fast, free, deterministic, typo tolerant).
  2. Optional LLM classifier (structured output) used only when the rules are unsure.

The intent is used to route (rule-based mode), to hint the LLM agent, to set ticket
priority, and to continue a conversation ("ORD1001." alone reuses the previous intent).
"""
import difflib
import re
from dataclasses import dataclass
from enum import Enum
from typing import Optional


class Intent(str, Enum):
    ORDER_STATUS = "ORDER_STATUS"
    DELIVERY_ESTIMATE = "DELIVERY_ESTIMATE"
    ORDER_DELAY = "ORDER_DELAY"
    ORDER_CANCELLATION = "ORDER_CANCELLATION"
    REFUND_REQUEST = "REFUND_REQUEST"
    RETURN_REQUEST = "RETURN_REQUEST"
    PAYMENT_ISSUE = "PAYMENT_ISSUE"
    PRODUCT_INFORMATION = "PRODUCT_INFORMATION"
    SHIPPING_INFORMATION = "SHIPPING_INFORMATION"
    DAMAGED_PRODUCT = "DAMAGED_PRODUCT"
    WRONG_PRODUCT = "WRONG_PRODUCT"
    GENERAL_FAQ = "GENERAL_FAQ"
    CUSTOMER_COMPLAINT = "CUSTOMER_COMPLAINT"
    HUMAN_SUPPORT = "HUMAN_SUPPORT"


# Intents that are about one specific order (so we need an order id).
ORDER_INTENTS = {
    Intent.ORDER_STATUS, Intent.DELIVERY_ESTIMATE, Intent.ORDER_DELAY,
    Intent.ORDER_CANCELLATION, Intent.REFUND_REQUEST, Intent.RETURN_REQUEST,
    Intent.PAYMENT_ISSUE, Intent.DAMAGED_PRODUCT, Intent.WRONG_PRODUCT,
}


@dataclass
class IntentResult:
    intent: Intent
    confidence: float
    matched: Optional[str] = None


# Priority order matters: the first rule that matches wins.
_RULES: list[tuple[Intent, list[str]]] = [
    (Intent.HUMAN_SUPPORT, [
        "human", "real person", "representative", "supervisor", "manager", "escalate",
        "talk to someone", "speak to someone", "customer care", "live agent", "human agent",
        "talk to a person", "speak to a person", "call me"]),
    (Intent.WRONG_PRODUCT, [
        "wrong item", "wrong product", "incorrect item", "incorrect product",
        "different product", "different item", "not what i ordered", "wrong size",
        "wrong color", "wrong colour", "received wrong", "sent wrong", "wrong thing"]),
    (Intent.DAMAGED_PRODUCT, [
        "damage", "broken", "cracked", "defect", "torn", "smashed", "dented",
        "leaking", "not working", "stopped working", "shattered"]),
    (Intent.ORDER_CANCELLATION, ["cancel", "cancellation", "dont want the order", "dont want this order"]),
    (Intent.REFUND_REQUEST, ["refund", "money back", "get my money", "reimburse", "refnd"]),
    (Intent.RETURN_REQUEST, ["return", "replace", "replacement", "exchange", "send back"]),
    (Intent.PAYMENT_ISSUE, [
        "payment", "paid", "charged", "deducted", "debited", "transaction", "upi",
        "card declined", "double charged", "invoice", "billing", "money was cut"]),
    (Intent.ORDER_DELAY, [
        "delay", "late", "not arrived", "not received", "not recieved", "hasnt arrived",
        "hasn't arrived", "has not arrived", "still not", "missing", "lost", "not delivered",
        "yet to", "taking too long", "stuck", "never received", "never arrived", "never got",
        "didnt receive", "didnt arrive", "didnt get my", "havent received", "haven't received",
        "not yet received", "undelivered", "where is my refund"]),
    (Intent.DELIVERY_ESTIMATE, [
        "when will", "when does", "when should", "how long", "estimated", "eta",
        "delivery date", "delivery time", "arriv", "expected", "by when", "what time", "reach me"]),
    (Intent.ORDER_STATUS, [
        "where is", "status", "track", "order details", "check my order", "whereabouts",
        "progress", "out for delivery", "shipped", "dispatch", "wheres my"]),
    (Intent.SHIPPING_INFORMATION, [
        "shipping", "courier", "carrier", "delivery charges", "shipping charges",
        "shipping cost", "free delivery", "international", "deliver to", "pincode", "pin code"]),
    (Intent.PRODUCT_INFORMATION, [
        "warranty", "specification", "specs", "size", "colour", "color", "material",
        "in stock", "available", "features", "product"]),
    (Intent.CUSTOMER_COMPLAINT, [
        "worst", "terrible", "horrible", "unacceptable", "disappointed", "angry",
        "frustrated", "furious", "fed up", "complaint", "complain", "pathetic",
        "useless", "ridiculous", "unhappy", "awful"]),
]

# "Asking about the rules", not "doing something to my order".
_POLICY_HINTS = [
    "policy", "policies", "terms", "how many days", "how long does", "how long do",
    "eligib", "do you offer", "what is your",
]

_WORD = re.compile(r"[a-z']+")


def _tokens(text: str) -> list[str]:
    return _WORD.findall(text.lower().replace("’", "'"))


def _matches(keyword: str, tokens: list[str], plain: str) -> bool:
    """tokens/plain have apostrophes removed ("hasn't" -> "hasnt"), as do keywords."""
    kw = keyword.replace("'", "")
    if " " in kw:
        if kw in plain:
            return True
        n = len(kw.split())
        if n == 2 and len(kw) >= 7:  # typo tolerance for phrases: "wher is" ~ "where is"
            for i in range(len(tokens) - n + 1):
                if difflib.SequenceMatcher(None, " ".join(tokens[i:i + n]), kw).ratio() >= 0.88:
                    return True
        return False
    for tok in tokens:
        if tok == kw:
            return True
        if len(kw) >= 5 and len(tok) >= 5:
            if tok.startswith(kw):                     # cancel -> cancelled, track -> tracking
                return True
            if difflib.SequenceMatcher(None, tok, kw).ratio() >= 0.82:   # cancle, refnd
                return True
    return False


_HAS_ORDER_ID = re.compile(r"\bord[\s\-_]*\d+", re.I)


def classify_intent(text: str) -> IntentResult:
    tokens = [t.replace("'", "") for t in _tokens(text)]
    normalized = " ".join(tokens)
    if not tokens:
        return IntentResult(Intent.GENERAL_FAQ, 0.0)

    for kw in _RULES[0][1]:
        if _matches(kw, tokens, normalized):
            return IntentResult(Intent.HUMAN_SUPPORT, 0.9, kw)

    # Questions about the rules go to the knowledge base, unless they name a specific order.
    if not _HAS_ORDER_ID.search(text):
        for hint in _POLICY_HINTS:
            if hint in normalized:
                return IntentResult(Intent.GENERAL_FAQ, 0.9, hint)

    for intent, keywords in _RULES[1:]:
        for kw in keywords:
            if _matches(kw, tokens, normalized):
                return IntentResult(intent, 0.85, kw)

    return IntentResult(Intent.GENERAL_FAQ, 0.3)


# --- sentiment ------------------------------------------------------------------
_FRUSTRATED = [
    "worst", "terrible", "horrible", "unacceptable", "angry", "frustrated", "furious",
    "fed up", "pathetic", "useless", "ridiculous", "awful", "disappointed", "unhappy",
    "waste", "scam", "fraud", "never again", "so slow", "still not", "again and again",
]


def detect_sentiment(text: str) -> str:
    """'frustrated' | 'grateful' | 'neutral' (cheap heuristic; the LLM sees the raw text too)."""
    low = text.lower()
    letters = [c for c in text if c.isalpha()]
    shouting = len(letters) >= 8 and sum(c.isupper() for c in letters) / len(letters) > 0.7
    if shouting or "!!" in text or any(w in low for w in _FRUSTRATED):
        return "frustrated"
    if re.search(r"\b(thanks|thank you|thx|great|awesome|appreciate)\b", low):
        return "grateful"
    return "neutral"


# --- optional LLM refinement ------------------------------------------------------
def classify_with_llm(text: str, llm, fallback: IntentResult) -> IntentResult:
    """Ask the LLM to pick one intent. Any failure returns the rule-based result."""
    try:
        from pydantic import BaseModel

        class _Out(BaseModel):
            intent: Intent
            confidence: float

        names = ", ".join(i.value for i in Intent)
        out = llm.with_structured_output(_Out).invoke(
            "Classify this customer-support message into exactly one intent from: "
            f"{names}.\nMessage: {text}"
        )
        return IntentResult(out.intent, max(0.0, min(1.0, out.confidence)), "llm")
    except Exception:  # noqa: BLE001
        return fallback
