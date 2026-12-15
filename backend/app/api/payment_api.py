from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from backend.app.core.database import get_db
from backend.app.schemas.payment_schemas import (
    PaymentIntentCreate,
    PaymentIntentResponse,
)
from backend.app.services.idempotency_service import (
    IdempotencyConflictError,
    IdempotencyService,
)
from backend.app.core.security import get_current_user


router = APIRouter(
    prefix="/payments",
    tags=["Payments"],
)


@router.post(
    "/intents",
    response_model=PaymentIntentResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_payment_intent(
    payment_data: PaymentIntentCreate,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
) -> PaymentIntentResponse:
    """
    Create or retrieve a PaymentIntent using a merchant-scoped
    idempotency key. Merchant identity comes from the authenticated
    account, never from caller-controlled request data.
    """
    try:
        payment_intent = IdempotencyService.get_or_create_payment_intent(
            db=db,
            payment_data=payment_data,
            merchant_id=current_user.id,
        )
    except IdempotencyConflictError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc

    return payment_intent
