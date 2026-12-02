"""Client for the shipment-tracking and payment-status APIs.

Handles timeouts (one retry), HTTP errors and 'not found' uniformly, so callers
only deal with ExternalAPIError(code, message).
"""
import logging
from typing import Optional

import httpx

from backend.config import get_settings
from backend.services import mock_backends

logger = logging.getLogger("support-bot.external")


class ExternalAPIError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code  # UPSTREAM_NOT_FOUND | UPSTREAM_TIMEOUT | UPSTREAM_ERROR
        self.message = message


def _fetch(kind: str, order_id: str) -> dict:
    """kind is 'shipments' or 'payments'."""
    s = get_settings()
    data: Optional[dict]

    if s.use_inprocess_mock_apis:
        fn = mock_backends.shipment_payload if kind == "shipments" else mock_backends.payment_payload
        try:
            data = fn(order_id)
        except Exception as exc:  # noqa: BLE001
            logger.exception("Mock %s backend failed", kind)
            raise ExternalAPIError("UPSTREAM_ERROR", f"{kind} service error") from exc
    else:
        url = f"{s.order_api_base_url.rstrip('/')}/{kind}/{order_id}"
        data, timed_out = None, False
        for attempt in (1, 2):  # one retry on timeout
            try:
                resp = httpx.get(
                    url,
                    headers={"X-API-Key": s.internal_api_key},
                    timeout=s.external_api_timeout_seconds,
                )
                if resp.status_code == 404:
                    data = None
                elif resp.status_code >= 400:
                    raise ExternalAPIError("UPSTREAM_ERROR", f"{kind} service returned {resp.status_code}")
                else:
                    data = resp.json()
                timed_out = False
                break
            except httpx.TimeoutException:
                logger.warning("Timeout calling %s (attempt %d)", url, attempt)
                timed_out = True
            except httpx.HTTPError as exc:
                logger.exception("HTTP error calling %s", url)
                raise ExternalAPIError("UPSTREAM_ERROR", f"{kind} service unreachable") from exc
        if timed_out:
            raise ExternalAPIError("UPSTREAM_TIMEOUT", f"{kind} service timed out")

    if data is None:
        raise ExternalAPIError("UPSTREAM_NOT_FOUND", f"no {kind} record for {order_id}")
    return data


def fetch_shipment(order_id: str) -> dict:
    return _fetch("shipments", order_id)


def fetch_payment(order_id: str) -> dict:
    return _fetch("payments", order_id)
