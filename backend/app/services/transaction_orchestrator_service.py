from uuid import UUID

from sqlalchemy.orm import Session

from backend.app.models.payment import PaymentIntent, Transaction
from backend.app.services.transaction_processing_service import (
    TransactionProcessingService,
)
from backend.app.services.transaction_state_service import (
    TransactionStateService,
)
from backend.app.processors.simulator_processor import ProcessorStatus


class PaymentIntentNotFoundError(ValueError):
    """Raised when the payment intent is absent or belongs to another merchant."""


class TransactionOrchestratorService:
    @staticmethod
    def start_transaction(
        db: Session,
        payment_intent_id: UUID,
        provider: str,
        outcome: str = "SUCCESS",
        merchant_id: UUID | None = None,
    ) -> Transaction:
        payment_query = db.query(PaymentIntent).filter(
            PaymentIntent.id == payment_intent_id
        )

        # API callers must supply the authenticated merchant ID. The optional
        # value remains available to trusted internal workflows and tests.
        if merchant_id is not None:
            payment_query = payment_query.filter(
                PaymentIntent.merchant_id == merchant_id
            )

        payment_intent = payment_query.with_for_update().first()

        if payment_intent is None:
            raise PaymentIntentNotFoundError("PaymentIntent not found")

        existing_transaction = (
            db.query(Transaction)
            .filter(Transaction.payment_intent_id == payment_intent.id)
            .first()
        )

        if existing_transaction is not None:
            return existing_transaction

        if payment_intent.status != "CREATED":
            raise ValueError(
                f"PaymentIntent cannot start transaction from "
                f"status {payment_intent.status}"
            )

        transaction = Transaction(
            payment_intent_id=payment_intent.id,
            transaction_reference=(
                f"TXN-{UUID(int=payment_intent.id.int).hex.upper()}"
            ),
            provider=provider,
            amount=payment_intent.amount,
            currency=payment_intent.currency,
            status="CREATED",
        )

        db.add(transaction)
        db.flush()

        TransactionStateService.transition_transaction(
            transaction,
            "PROCESSING",
        )

        try:
            processor_outcome = ProcessorStatus(outcome.upper())
        except ValueError:
            db.rollback()
            raise ValueError(
                f"Unsupported processor outcome: {outcome}"
            )

        try:
            return TransactionProcessingService.process_transaction(
                db=db,
                payment_intent=payment_intent,
                transaction=transaction,
                processor_outcome=processor_outcome,
            )
        except Exception:
            db.rollback()
            raise
