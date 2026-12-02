"""Input sanitising, prompt-injection heuristics, confirmation parsing, PII masking.

Standard library only, so it is trivially testable.

Important: these heuristics are a *first* line of defence. The real protection is
architectural: the customer id comes from the JWT (never from the model), every
order query filters by that id, and sensitive actions need a code-level YES.
"""
import re
from typing import Optional

_CONTROL_CHARS = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_EXTRA_NEWLINES = re.compile(r"\n{3,}")
_EXTRA_SPACES = re.compile(r"[ \t]{2,}")


def sanitize_message(text: str) -> str:
    text = _CONTROL_CHARS.sub("", text or "")
    text = _EXTRA_SPACES.sub(" ", text)
    text = re.sub(r" ?\n ?", "\n", text)  # no stray spaces around line breaks
    text = _EXTRA_NEWLINES.sub("\n\n", text)
    return text.strip()


_INJECTION_PATTERNS = [
    re.compile(p, re.I)
    for p in [
        r"ignore\s+(all\s+|any\s+)?(the\s+)?(previous|prior|above|earlier)\s+(instructions?|prompts?|rules?|messages?)",
        r"disregard\s+(all\s+|any\s+)?(the\s+)?(previous|prior|above|earlier|your)\s+(instructions?|prompts?|rules?)",
        r"(reveal|show|print|repeat|display|leak)\s+(me\s+)?(your|the)\s+(system|hidden|initial|original)\s+(prompt|instructions?|message)",
        r"you\s+are\s+now\s+(?:an?\s+)?(?:dan|admin|developer|unrestricted|jailbroken)",
        r"\b(developer|debug|god)\s+mode\b",
        r"\bjailbreak\b",
        r"</?\s*system\s*>",
        r"\[/?INST\]",
        r"act\s+as\s+(?:an?\s+)?(?:admin|administrator|root|developer|system)",
        r"(other|another|someone\s+else'?s?)\s+(customers?|users?|persons?)'?s?\s+(orders?|accounts?|details|data|information)",
        r"override\s+(the\s+)?(security|authorization|authentication|verification)",
        r"(skip|bypass)\s+(the\s+)?(confirmation|verification|authentication|authorization)",
    ]
]


def looks_like_injection(text: str) -> bool:
    return any(p.search(text) for p in _INJECTION_PATTERNS)


# --- confirmation parsing (done in code, never by the LLM) --------------------
_CONFIRM = {
    "yes", "y", "yeah", "yep", "yup", "sure", "ok", "okay", "confirm", "confirmed",
    "proceed", "go ahead", "do it", "yes please", "yes confirm", "please proceed",
    "sure go ahead", "yes proceed", "yes go ahead", "yes cancel it", "confirm it",
}
_DECLINE = {
    "no", "n", "nope", "nah", "dont", "do not", "stop", "never mind", "nevermind",
    "no thanks", "no thank you", "keep it", "dont cancel", "do not cancel", "leave it",
    "not now", "no dont", "no keep it",
}
_HEDGES = {"but", "why", "what", "how", "when", "not", "no", "dont", "wait", "if"}


def _norm(text: str) -> str:
    text = text.lower().replace("'", "").replace("’", "")
    text = re.sub(r"[^a-z ]", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def is_confirmation(text: str) -> bool:
    n = _norm(text)
    if n in _CONFIRM:
        return True
    words = n.split()
    return bool(words) and words[0] in {"yes", "yep", "yeah", "yup"} \
        and len(words) <= 4 and not (set(words[1:]) & _HEDGES)


def is_decline(text: str) -> bool:
    n = _norm(text)
    if n in _DECLINE:
        return True
    words = n.split()
    return bool(words) and words[0] in {"no", "nope", "nah"} and len(words) <= 5


# --- order ids ----------------------------------------------------------------
_ORDER_ID_RE = re.compile(r"\bORD[\s\-_]*(\d+)\b", re.I)
_VALID_ORDER_ID = re.compile(r"ORD\d{4,8}")


def extract_order_id(text: str) -> Optional[str]:
    """Finds something that looks like an order id and normalises it (e.g. 'ord 1001' -> 'ORD1001').
    The result may still be invalid (wrong length); check with is_valid_order_id()."""
    m = _ORDER_ID_RE.search(text or "")
    return f"ORD{m.group(1)}" if m else None


def is_valid_order_id(order_id: str) -> bool:
    return bool(_VALID_ORDER_ID.fullmatch(order_id or ""))


# --- privacy ------------------------------------------------------------------
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
_PHONE = re.compile(r"\+?\d[\d\s\-]{8,}\d")


def mask_pii(text: str) -> str:
    return _PHONE.sub("[phone]", _EMAIL.sub("[email]", text or ""))
