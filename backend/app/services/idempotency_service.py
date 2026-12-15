import hashlib
import json
from decimal import Decimal
from uuid import UUID

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend.app.models.payment import PaymentIntent
from backend.app.schemas.payment_schemas import PaymentIntentCreate


class IdempotencyConflictError(ValueError):
    """Raised when a key is reused for a different payment request."""


class IdempotencyService:
    @staticmethod
    def _fingerprint(payment_data: PaymentIntentCreate) -> str:
        canonical_payload = {
            "merchant_reference": payment_data.merchant_reference.strip(),
            "amount": format(
                Decimal(payment_data.amount).quantize(Decimal("0.01")),
                ".2f",
            ),
            "currency": payment_data.currency.strip().upper(),
        }
        serialized = json.dumps(
            canonical_payload,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
        return hashlib.sha256(serialized).hexdigest()

    @staticmethod
    def _validate_replay(
        existing_payment: PaymentIntent,
        request_fingerprint: str,
    ) -> PaymentIntent:
        # Legacy rows have no fingerprint, so their original request cannot
        # be verified. Reject reuse rather than risk duplicate execution.
        if (
            existing_payment.request_fingerprint is None
            or existing_payment.request_fingerprint != request_fingerprint
        ):
            raise IdempotencyConflictError(
                "Idempotency key has already been used with a different request"
            )
        return existing_payment

    @staticmethod
    def get_or_create_payment_intent(
        db: Session,
        payment_data: PaymentIntentCreate,
        merchant_id: UUID,
    ) -> PaymentIntent:
        request_fingerprint = IdempotencyService._fingerprint(payment_data)
        idempotency_key = payment_data.idempotency_key

        existing_payment = (
            db.query(PaymentIntent)
            .filter(
                PaymentIntent.merchant_id == merchant_id,
                PaymentIntent.idempotency_key == idempotency_key,
            )
            .first()
        )

        if existing_payment is not None:
            return IdempotencyService._validate_replay(
                existing_payment,
                request_fingerprint,
            )

        # Protect against re-executing a key that was persisted before
        # merchant ownership and request fingerprints were introduced.
        legacy_payment = (
            db.query(PaymentIntent)
            .filter(
                PaymentIntent.merchant_id.is_(None),
                PaymentIntent.idempotency_key == idempotency_key,
            )
            .first()
        )
        if legacy_payment is not None:
            raise IdempotencyConflictError(
                "Idempotency key belongs to a legacy payment and cannot be reused"
            )

        payment_intent = PaymentIntent(
            merchant_id=merchant_id,
            merchant_reference=payment_data.merchant_reference.strip(),
            idempotency_key=idempotency_key,
            request_fingerprint=request_fingerprint,
            amount=payment_data.amount,
            currency=payment_data.currency.strip().upper(),
            status="CREATED",
        )

        db.add(payment_intent)

        try:
            db.commit()
        except IntegrityError:
            db.rollback()

            # A concurrent request may have won the unique-key race.
            # Only treat the failure as a replay when the same merchant/key
            # pair now exists; preserve unrelated integrity errors.
            existing_payment = (
                db.query(PaymentIntent)
                .filter(
                    PaymentIntent.merchant_id == merchant_id,
                    PaymentIntent.idempotency_key == idempotency_key,
                )
                .first()
            )

            if existing_payment is None:
                raise

            return IdempotencyService._validate_replay(
                existing_payment,
                request_fingerprint,
            )

        db.refresh(payment_intent)
        return payment_intent
