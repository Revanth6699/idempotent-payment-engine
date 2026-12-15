from uuid import UUID

from sqlalchemy.orm import Session

from backend.app.models.payment import PaymentIntent
from backend.app.schemas.payment_schemas import PaymentIntentCreate
from backend.app.services.idempotency_service import IdempotencyService


class PaymentService:
    @staticmethod
    def create_payment_intent(
        db: Session,
        payment_data: PaymentIntentCreate,
        merchant_id: UUID,
    ) -> PaymentIntent:
        """Create a payment through the authoritative idempotency service."""
        return IdempotencyService.get_or_create_payment_intent(
            db=db,
            payment_data=payment_data,
            merchant_id=merchant_id,
        )
