"""Shared FastAPI dependencies: authentication and rate limiting."""
import hmac
import threading
import time
from collections import defaultdict, deque
from dataclasses import dataclass
from typing import Optional

from fastapi import Depends, Header, HTTPException, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from backend.config import get_settings
from backend.database import crud, models
from backend.database.connection import get_db
from backend.security import decode_access_token, decode_token

bearer = HTTPBearer(auto_error=False)


def get_current_customer(
    creds: HTTPAuthorizationCredentials = Depends(bearer),
    db: Session = Depends(get_db),
) -> models.Customer:
    unauthorized = HTTPException(
        status_code=401,
        detail={"code": "UNAUTHORIZED", "message": "Please sign in to continue."},
        headers={"WWW-Authenticate": "Bearer"},
    )
    if creds is None:
        raise unauthorized
    customer_id = decode_access_token(creds.credentials)
    customer = crud.get_customer(db, customer_id) if customer_id else None
    if customer is None:
        raise unauthorized
    return customer


class SlidingWindowLimiter:
    """In-memory limiter (per process). Use Redis if you run several workers."""

    def __init__(self, window_seconds: int = 60):
        self.window = window_seconds
        self.hits: dict[str, deque] = defaultdict(deque)
        self.lock = threading.Lock()

    def allow(self, key: str, limit: int) -> tuple[bool, int]:
        now = time.monotonic()
        with self.lock:
            q = self.hits[key]
            while q and now - q[0] > self.window:
                q.popleft()
            if len(q) >= limit:
                return False, max(1, int(self.window - (now - q[0])))
            q.append(now)
            return True, 0


_chat_limiter = SlidingWindowLimiter()
_login_limiter = SlidingWindowLimiter()


def _enforce(limiter: SlidingWindowLimiter, key: str, limit: int) -> None:
    ok, retry_after = limiter.allow(key, limit)
    if not ok:
        raise HTTPException(
            status_code=429,
            detail={"code": "RATE_LIMITED", "message": "You're sending messages too quickly. Please wait a moment."},
            headers={"Retry-After": str(retry_after)},
        )


def chat_rate_limit(customer: models.Customer = Depends(get_current_customer)) -> models.Customer:
    """Authenticates AND rate-limits per customer."""
    _enforce(_chat_limiter, customer.id, get_settings().rate_limit_per_minute)
    return customer


def login_rate_limit(request: Request) -> None:
    ip = request.client.host if request.client else "unknown"
    _enforce(_login_limiter, ip, get_settings().login_rate_limit_per_minute)


_voice_limiter = SlidingWindowLimiter()


def voice_rate_limit(customer: models.Customer = Depends(get_current_customer)) -> models.Customer:
    """Speech generation is slow/costly, so it has its own per-customer bucket."""
    _enforce(_voice_limiter, customer.id, get_settings().rate_limit_per_minute)
    return customer


# --- role-based access: customer | agent | admin --------------------------------------------
@dataclass
class Principal:
    role: str  # "customer" | "agent" | "admin"
    customer: Optional[models.Customer] = None
    agent_id: Optional[str] = None

    @property
    def is_staff(self) -> bool:
        return self.role in {"agent", "admin"}


def get_principal(
    creds: HTTPAuthorizationCredentials = Depends(bearer),
    x_admin_key: str = Header(default=""),
    db: Session = Depends(get_db),
) -> Principal:
    """Who is calling? A staff JWT, a customer JWT, or (for scripts) the X-Admin-Key header."""
    admin_key = get_settings().admin_api_key
    if admin_key and x_admin_key and hmac.compare_digest(x_admin_key, admin_key):
        return Principal(role="admin", agent_id="ADMIN-KEY")
    claims = decode_token(creds.credentials) if creds else None
    if claims:
        if claims["role"] == "customer":
            customer = crud.get_customer(db, claims["sub"])
            if customer:
                return Principal(role="customer", customer=customer)
        else:
            agent = crud.get_agent(db, claims["sub"])
            if agent and agent.active and agent.role == claims["role"]:
                return Principal(role=agent.role, agent_id=agent.id)
    raise HTTPException(
        status_code=401,
        detail={"code": "UNAUTHORIZED", "message": "Please sign in to continue."},
        headers={"WWW-Authenticate": "Bearer"},
    )


def require_staff(principal: Principal = Depends(get_principal)) -> Principal:
    if not principal.is_staff:
        raise HTTPException(
            status_code=403,
            detail={"code": "FORBIDDEN", "message": "This action is for support staff only."},
        )
    return principal
