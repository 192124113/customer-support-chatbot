"""Builds the sentence(s) spoken on the notification call. Standard library only.

Privacy: the script contains the ticket id, priority, order id and a generic one-line description
of the problem. It never contains the customer's name, phone, e-mail, address or their own words;
the support person reads those in the dashboard after signing in.
"""
import re
from typing import Optional
from xml.sax.saxutils import escape

from backend.services.ticket_classifier import CATEGORY_SENTENCES


def spell_out(token: str) -> str:
    """'TKT-1A2B' -> 'T, K, T, 1, A, 2, B' so a text-to-speech voice reads every character."""
    return ", ".join(ch for ch in token if ch.isalnum())


def build_call_script(
    ticket_id: str, priority: str, category: Optional[str], order_id: Optional[str]
) -> str:
    issue = CATEGORY_SENTENCES.get(category or "GENERAL", CATEGORY_SENTENCES["GENERAL"])
    parts = [
        "Hello! This is your AI customer support assistant.",
        f"You have received a new {priority.lower()} priority customer support ticket.",
        f"Ticket ID: {spell_out(ticket_id)}.",
        f"Customer issue: {issue}",
    ]
    if order_id:
        parts.append(f"Order ID: {spell_out(order_id)}.")
    parts.append(f"Priority: {priority.capitalize()}.")
    parts.append("Please review this ticket in your support dashboard.")
    parts.append("Thank you.")
    return " ".join(parts)


def to_twiml(script: str) -> str:
    """Wraps the script as TwiML. Repeated once so a missed word can be heard again."""
    safe = escape(script)
    return f'<Response><Say voice="alice" language="en-IN">{safe}</Say><Pause length="1"/><Say voice="alice" language="en-IN">{safe}</Say></Response>'


_E164 = re.compile(r"^\+[1-9]\d{7,14}$")


def is_valid_phone(number: str) -> bool:
    return bool(_E164.match((number or "").strip()))


def mask_phone(number: str) -> str:
    n = (number or "").strip()
    return f"{n[:3]}{'*' * max(0, len(n) - 5)}{n[-2:]}" if len(n) > 5 else "***"
