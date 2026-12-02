"""Decides a ticket's category and priority from what the customer said.

Standard library only. Rules, not an LLM, on purpose: priority decides whether a person's phone
rings, so it must be predictable, testable and impossible to talk the model out of.

Priorities (spec):
  CRITICAL  fraud, security incidents, serious payment problems (money taken but order failed, double charge)
  HIGH      missing orders, failed deliveries, damaged/wrong items, serious complaints
  MEDIUM    delayed orders, returns, refund follow-ups, ordinary payment questions, asks for a human
  LOW       general questions and non-urgent requests
"""
import re
from typing import Optional

PRIORITIES = ["LOW", "MEDIUM", "HIGH", "CRITICAL"]


def priority_rank(priority: Optional[str]) -> int:
    try:
        return PRIORITIES.index((priority or "").upper())
    except ValueError:
        return 1  # unknown -> MEDIUM


def max_priority(a: Optional[str], b: Optional[str]) -> str:
    return PRIORITIES[max(priority_rank(a), priority_rank(b))]


def normalize_priority(value: Optional[str], default: str = "MEDIUM") -> str:
    v = (value or "").upper()
    return v if v in PRIORITIES else default


# One plain sentence per category. Used for the phone script, so it deliberately contains no
# customer name, phone, e-mail, address or free text.
CATEGORY_SENTENCES = {
    "FRAUD_SECURITY": "The customer reports a possible fraud or security problem.",
    "PAYMENT": "The customer has a serious payment problem.",
    "MISSING_ORDER": "The customer reports that an order has not been received.",
    "DELIVERY_FAILED": "The customer reports a failed delivery.",
    "DAMAGED_ITEM": "The customer received a damaged item.",
    "WRONG_ITEM": "The customer received the wrong item.",
    "COMPLAINT": "The customer has raised a serious complaint.",
    "DELIVERY_DELAY": "The customer's order is delayed.",
    "REFUND": "The customer needs help with a refund.",
    "RETURN": "The customer needs help with a return.",
    "HUMAN_REQUEST": "The customer asked to speak with a human agent.",
    "GENERAL": "The customer needs help from a human agent.",
}


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "").lower().replace("'", "").replace("’", ""))


_FRAUD = re.compile(
    r"\b(fraud\w*|scam\w*|phishing|hacked|stolen|identity theft|unauthori[sz]ed|"
    r"security breach|account (was )?compromised|someone else (used|ordered|logged))\b"
)
_PAYMENT_SERIOUS = re.compile(
    r"(charged|debited|deducted|billed)\s+(twice|two times|2 times|double|again)"
    r"|double\s*(charge|charged|debit|debited|payment|deduct\w*)"
    r"|\b(deducted|debited)\b"
)
_LOST = re.compile(r"\b(lost|missing)\b")
_NOT_RECEIVED = re.compile(
    r"\b(never|not|didnt|dint|havent|hasnt|wasnt|dont)\b\W+(?:\w+\W+){0,3}"
    r"(received|receive|arrived|arrive|got|get|delivered)"
)
_SAYS_DELIVERED = re.compile(r"\b(shows?|showing|marked|says?|status|tracking|listed)\b.{0,25}\bdelivered\b")
_DELIVERY_FAILED = re.compile(
    r"(delivery|attempt)\s+(has\s+|was\s+)?(failed|unsuccessful)|failed\s+delivery|"
    r"courier\s+(refused|returned|couldnt)|returned to (sender|warehouse)"
)
_DAMAGED = re.compile(r"\b(damage\w*|broken|defect\w*|cracked|torn|smashed|dented|leaking|shattered)\b|not working|stopped working")
_WRONG = re.compile(r"wrong (item|product|size|colou?r|thing)|incorrect (item|product)|not what i ordered|different (item|product)")
_COMPLAINT = re.compile(
    r"\b(worst|terrible|horrible|unacceptable|disgusting|pathetic|useless|ridiculous|furious|"
    r"fed up|complaint|complain|outraged|appalling|awful)\b"
)
_PAYMENT = re.compile(r"\b(payment|paid|charged|transaction|upi|billing|invoice|card declined)\b")
_REFUND = re.compile(r"\b(refund\w*|money back|reimburse\w*)\b")
_RETURN = re.compile(r"\b(return\w*|replace\w*|exchange|send back)\b")
_DELAY = re.compile(r"\b(delay\w*|late|stuck|taking too long|not arrived|yet to)\b")
_HUMAN = re.compile(r"\b(human|real person|representative|supervisor|manager|live agent|customer care)\b")


def is_missing_order_claim(text: str, order_status: Optional[str] = None) -> bool:
    """True when the customer says an order is lost, or never came although it should have."""
    t = _norm(text)
    if _LOST.search(t):
        return True
    if _NOT_RECEIVED.search(t):
        return bool(
            order_status == "DELIVERED" or _SAYS_DELIVERED.search(t) or re.search(r"\bnever\b", t)
        )
    return False


def is_serious_payment_problem(text: str) -> bool:
    return bool(_PAYMENT_SERIOUS.search(_norm(text)))


def is_security_issue(text: str) -> bool:
    return bool(_FRAUD.search(_norm(text)))


def classify_ticket(
    text: str,
    intent: Optional[str] = None,
    sentiment: str = "neutral",
    order_status: Optional[str] = None,
) -> tuple[str, str]:
    """Returns (category, priority)."""
    t = _norm(text)

    if _FRAUD.search(t):
        category, priority = "FRAUD_SECURITY", "CRITICAL"
    elif _PAYMENT_SERIOUS.search(t):
        category, priority = "PAYMENT", "CRITICAL"
    elif is_missing_order_claim(t, order_status):
        category, priority = "MISSING_ORDER", "HIGH"
    elif _DELIVERY_FAILED.search(t):
        category, priority = "DELIVERY_FAILED", "HIGH"
    elif intent == "DAMAGED_PRODUCT" or _DAMAGED.search(t):
        category, priority = "DAMAGED_ITEM", "HIGH"
    elif intent == "WRONG_PRODUCT" or _WRONG.search(t):
        category, priority = "WRONG_ITEM", "HIGH"
    elif intent == "CUSTOMER_COMPLAINT" or _COMPLAINT.search(t):
        category, priority = "COMPLAINT", "HIGH"
    elif intent == "HUMAN_SUPPORT" or _HUMAN.search(t):
        category, priority = "HUMAN_REQUEST", "MEDIUM"
    elif intent == "PAYMENT_ISSUE" or _PAYMENT.search(t):
        category, priority = "PAYMENT", "MEDIUM"
    elif intent == "REFUND_REQUEST" or _REFUND.search(t):
        category, priority = "REFUND", "MEDIUM"
    elif intent == "RETURN_REQUEST" or _RETURN.search(t):
        category, priority = "RETURN", "MEDIUM"
    elif intent in {"ORDER_DELAY", "DELIVERY_ESTIMATE"} or _DELAY.search(t):
        category, priority = "DELIVERY_DELAY", "MEDIUM"
    else:
        category, priority = "GENERAL", "LOW"

    # an upset customer with a real problem is more urgent than the same problem from a calm one
    if sentiment == "frustrated" and category != "GENERAL":
        priority = max_priority(priority, "HIGH")
    return category, priority
