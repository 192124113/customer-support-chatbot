"""Mock 'external' shipment and payment APIs.

Used when USE_INPROCESS_MOCK_APIS=false, so the chatbot talks to them over real HTTP
(with timeouts and an API key), exactly as it would to a courier or payment gateway.
These are service-to-service endpoints: protected by X-API-Key, not by customer login.
"""
import hmac

from fastapi import APIRouter, Depends, Header, HTTPException

from backend.config import get_settings
from backend.services import mock_backends

router = APIRouter(prefix="/mock", tags=["mock external APIs"])


def require_api_key(x_api_key: str = Header(default="")):
    if not hmac.compare_digest(x_api_key, get_settings().internal_api_key):
        raise HTTPException(status_code=401, detail={"code": "BAD_API_KEY", "message": "Invalid API key."})


@router.get("/shipments/{order_id}", dependencies=[Depends(require_api_key)])
def shipment(order_id: str):
    data = mock_backends.shipment_payload(order_id)
    if data is None:
        raise HTTPException(status_code=404, detail={"code": "NOT_FOUND", "message": "No shipment."})
    return data


@router.get("/payments/{order_id}", dependencies=[Depends(require_api_key)])
def payment(order_id: str):
    data = mock_backends.payment_payload(order_id)
    if data is None:
        raise HTTPException(status_code=404, detail={"code": "NOT_FOUND", "message": "No payment."})
    return data
