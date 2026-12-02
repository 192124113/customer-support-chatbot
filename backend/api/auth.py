"""Sign-in endpoints. The JWT's subject is the ONLY source of customer identity."""
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from backend.api.deps import get_current_customer, login_rate_limit
from backend.database import crud, models
from backend.database.connection import get_db
from backend.schemas import LoginRequest, TokenResponse
from backend.security import create_access_token, verify_password

router = APIRouter(prefix="/auth", tags=["auth"])


@router.post("/login", response_model=TokenResponse, dependencies=[Depends(login_rate_limit)])
def login(body: LoginRequest, db: Session = Depends(get_db)):
    customer = crud.get_customer_by_email(db, body.email)
    # same error for unknown email and wrong password (no account enumeration)
    if customer is None or not verify_password(body.password, customer.password_hash):
        raise HTTPException(
            status_code=401,
            detail={"code": "INVALID_CREDENTIALS", "message": "Incorrect email or password."},
        )
    return TokenResponse(
        access_token=create_access_token(customer.id), customer_id=customer.id, name=customer.name
    )


@router.get("/me")
def me(customer: models.Customer = Depends(get_current_customer)):
    return {"customer_id": customer.id, "name": customer.name, "email": customer.email}


@router.post("/agent-login", dependencies=[Depends(login_rate_limit)])
def agent_login(body: LoginRequest, db: Session = Depends(get_db)):
    """Staff sign-in. The token carries the role, so customer tokens can never open staff endpoints."""
    agent = crud.get_agent_by_email(db, body.email)
    if agent is None or not agent.active or not verify_password(body.password, agent.password_hash):
        raise HTTPException(
            status_code=401,
            detail={"code": "INVALID_CREDENTIALS", "message": "Incorrect email or password."},
        )
    return {
        "access_token": create_access_token(agent.id, role=agent.role),
        "token_type": "bearer", "agent_id": agent.id, "name": agent.name, "role": agent.role,
    }
