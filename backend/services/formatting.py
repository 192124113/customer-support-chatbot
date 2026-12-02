"""Human-friendly formatting of dates, money and statuses (display timezone aware)."""
from datetime import datetime, timezone
from typing import Optional, Union
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from backend.config import get_settings
from backend.timeutil import utcnow

STATUS_LABELS = {
    "PAYMENT_PENDING": "awaiting payment",
    "PLACED": "placed",
    "PROCESSING": "being prepared",
    "SHIPPED": "shipped",
    "IN_TRANSIT": "in transit",
    "OUT_FOR_DELIVERY": "out for delivery",
    "DELIVERED": "delivered",
    "CANCELLED": "cancelled",
    "RETURN_REQUESTED": "in the return process",
}

_SYMBOLS = {"INR": "₹", "USD": "$", "EUR": "€"}


def status_label(status: str) -> str:
    return STATUS_LABELS.get(status, status.lower().replace("_", " "))


def _tz():
    try:
        return ZoneInfo(get_settings().display_timezone)
    except ZoneInfoNotFoundError:
        return timezone.utc


def _parse(value: Union[None, str, datetime]) -> Optional[datetime]:
    if isinstance(value, str):
        return datetime.fromisoformat(value)
    return value


def to_local(dt: datetime) -> datetime:
    """Convert a naive-UTC datetime to the display timezone."""
    return dt.replace(tzinfo=timezone.utc).astimezone(_tz())


def _fmt_time(dt: datetime) -> str:
    hour = dt.hour % 12 or 12
    ampm = "AM" if dt.hour < 12 else "PM"
    return f"{hour}:{dt.minute:02d} {ampm}" if dt.minute else f"{hour} {ampm}"


def _day_word(dt: datetime, today: datetime) -> str:
    delta = (dt.date() - today.date()).days
    if delta == 0:
        return "today"
    if delta == 1:
        return "tomorrow"
    if delta == -1:
        return "yesterday"
    return f"{dt.day} {dt.strftime('%b')}"


def format_dt(value) -> str:
    dt = _parse(value)
    if dt is None:
        return ""
    local = to_local(dt)
    return f"{_day_word(local, to_local(utcnow()))}, {_fmt_time(local)}"


def format_eta(start, end, now: Optional[datetime] = None) -> Optional[str]:
    start, end = _parse(start), _parse(end)
    if not start and not end:
        return None
    today = to_local(now or utcnow())
    if start and end:
        s, e = to_local(start), to_local(end)
        if s.date() == e.date():
            return f"{_day_word(s, today)} between {_fmt_time(s)} and {_fmt_time(e)}"
        return (f"between {_day_word(s, today)} {_fmt_time(s)} "
                f"and {_day_word(e, today)} {_fmt_time(e)}")
    only = to_local(end or start)
    return f"by {_day_word(only, today)} {_fmt_time(only)}"


def format_money(amount: float, currency: str = "INR") -> str:
    symbol = _SYMBOLS.get(currency, currency + " ")
    if float(amount).is_integer():
        return f"{symbol}{amount:,.0f}"
    return f"{symbol}{amount:,.2f}"
