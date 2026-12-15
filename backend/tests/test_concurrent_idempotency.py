from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from uuid import uuid4

from sqlalchemy import func

from backend.app.core.database import SessionLocal
from backend.app.models.payment import PaymentIntent
from backend.app.models.user_model import User
from backend.app.schemas.payment_schemas import PaymentIntentCreate
from backend.app.services.idempotency_service import IdempotencyService


def create_test_merchant():
    db = SessionLocal()
    suffix = uuid4().hex

    try:
        merchant = User(
            user_id=f"USR-{suffix[:10].upper()}",
            first_name="Concurrency",
            last_name="Test",
            email=f"{suffix}@idempotency.test",
            mobile_number=f"+91{suffix[:10]}",
            password_hash="test-only-hash",
            is_active=True,
        )
        db.add(merchant)
        db.commit()
        db.refresh(merchant)
        return merchant.id
    finally:
        db.close()


def create_payment_intent(idempotency_key: str, merchant_id):
    db = SessionLocal()

    try:
        payment_data = PaymentIntentCreate(
            merchant_reference="CONCURRENT-TEST",
            idempotency_key=idempotency_key,
            amount=Decimal("100.00"),
            currency="INR",
        )

        payment_intent = IdempotencyService.get_or_create_payment_intent(
            db,
            payment_data,
            merchant_id=merchant_id,
        )

        return payment_intent.id

    finally:
        db.close()


def test_concurrent_idempotency():
    merchant_id = create_test_merchant()
    idempotency_key = "CONCURRENT-" + uuid4().hex

    with ThreadPoolExecutor(max_workers=5) as executor:
        returned_ids = list(
            executor.map(
                lambda _: create_payment_intent(idempotency_key, merchant_id),
                range(5),
            )
        )

    db = SessionLocal()

    try:
        database_count = (
            db.query(func.count(PaymentIntent.id))
            .filter(
                PaymentIntent.merchant_id == merchant_id,
                PaymentIntent.idempotency_key == idempotency_key,
            )
            .scalar()
        )

    finally:
        db.close()

    assert len(set(returned_ids)) == 1
    assert database_count == 1
