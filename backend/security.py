"""Password hashing and JWT helpers."""
import hashlib
import hmac
import os
from datetime import timedelta
from typing import Optional

from jose import JWTError, jwt

from backend.config import get_settings
from backend.timeutil import utcnow

_ITERATIONS = 200_000


def hash_password(password: str) -> str:
    salt = os.urandom(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, _ITERATIONS)
    return f"{salt.hex()}${digest.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        salt_hex, digest_hex = stored.split("$", 1)
        digest = hashlib.pbkdf2_hmac(
            "sha256", password.encode("utf-8"), bytes.fromhex(salt_hex), _ITERATIONS
        )
        return hmac.compare_digest(digest.hex(), digest_hex)
    except (ValueError, AttributeError):
        return False


def create_access_token(subject: str, role: str = "customer") -> str:
    """Customers: subject = customer id. Staff: subject = agent id, role = 'agent' or 'admin'."""
    s = get_settings()
    payload = {
        "sub": subject,
        "role": role,
        "exp": utcnow() + timedelta(minutes=s.jwt_expire_minutes),
    }
    return jwt.encode(payload, s.jwt_secret, algorithm=s.jwt_algorithm)


def decode_token(token: str) -> Optional[dict]:
    """Returns {'sub', 'role'} or None if the token is invalid/expired."""
    s = get_settings()
    try:
        payload = jwt.decode(token, s.jwt_secret, algorithms=[s.jwt_algorithm])
    except JWTError:
        return None
    if not payload.get("sub"):
        return None
    return {"sub": payload["sub"], "role": payload.get("role", "customer")}


def decode_access_token(token: str) -> Optional[str]:
    """Customer id from a CUSTOMER token, else None (staff tokens never act as customers)."""
    claims = decode_token(token)
    if claims is None or claims["role"] != "customer":
        return None
    return claims["sub"]
