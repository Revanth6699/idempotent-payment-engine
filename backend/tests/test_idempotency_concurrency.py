from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy import func

from backend.app.core.database import SessionLocal
from backend.app.models.payment import PaymentIntent, Transaction
from backend.app.models.user_model import User
from backend.app.schemas.payment_schemas import PaymentIntentCreate
from backend.app.services.idempotency_service import (
    IdempotencyConflictError,
    IdempotencyService,
)
from backend.app.services.transaction_orchestrator_service import (
    PaymentIntentNotFoundError,
    TransactionOrchestratorService,
)


def create_test_merchant():
    db = SessionLocal()
    suffix = uuid4().hex

    try:
        merchant = User(
            user_id=f"USR-{suffix[:10].upper()}",
            first_name="Idempotency",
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
    """
    Concurrent requests from one merchant using the same key and payload
    must return the same persisted PaymentIntent.
    """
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


def create_transaction(payment_intent_id):
    db = SessionLocal()

    try:
        transaction = TransactionOrchestratorService.start_transaction(
            db=db,
            payment_intent_id=payment_intent_id,
            provider="SIMULATOR",
            outcome="SUCCESS",
        )

        return transaction.id

    finally:
        db.close()


def test_concurrent_transaction_idempotency():
    """
    Multiple concurrent transaction-start requests for the same
    PaymentIntent must result in only one financial Transaction.
    """
    setup_db = SessionLocal()

    try:
        run_id = uuid4().hex[:12]

        payment_intent = PaymentIntent(
            merchant_reference=f"CONCURRENT-IDEMP-{run_id}",
            idempotency_key=f"CONCURRENT-IDEMP-{run_id}",
            amount=Decimal("100.00"),
            currency="INR",
            status="CREATED",
        )

        setup_db.add(payment_intent)
        setup_db.commit()
        setup_db.refresh(payment_intent)

        payment_intent_id = payment_intent.id

    finally:
        setup_db.close()

    with ThreadPoolExecutor(max_workers=10) as executor:
        results = list(
            executor.map(
                create_transaction,
                [payment_intent_id] * 10,
            )
        )

    transaction_ids = [
        result
        for result in results
        if result is not None
    ]

    assert len(transaction_ids) == 10
    assert len(set(transaction_ids)) == 1

    verification_db = SessionLocal()

    try:
        transaction_count = (
            verification_db.query(func.count(Transaction.id))
            .filter(
                Transaction.payment_intent_id == payment_intent_id
            )
            .scalar()
        )

        assert transaction_count == 1

    finally:
        verification_db.close()


def test_same_merchant_key_with_different_payload_returns_conflict():
    merchant_id = create_test_merchant()
    idempotency_key = "PAYLOAD-" + uuid4().hex

    first_request = PaymentIntentCreate(
        merchant_reference="ORDER-100",
        idempotency_key=idempotency_key,
        amount=Decimal("100.00"),
        currency="INR",
    )
    changed_request = PaymentIntentCreate(
        merchant_reference="ORDER-100",
        idempotency_key=idempotency_key,
        amount=Decimal("101.00"),
        currency="INR",
    )

    db = SessionLocal()
    try:
        IdempotencyService.get_or_create_payment_intent(
            db,
            first_request,
            merchant_id=merchant_id,
        )

        with pytest.raises(IdempotencyConflictError):
            IdempotencyService.get_or_create_payment_intent(
                db,
                changed_request,
                merchant_id=merchant_id,
            )
    finally:
        db.close()


def test_different_merchants_can_reuse_same_idempotency_key():
    first_merchant_id = create_test_merchant()
    second_merchant_id = create_test_merchant()
    idempotency_key = "CROSS-MERCHANT-" + uuid4().hex
    payment_data = PaymentIntentCreate(
        merchant_reference="SHARED-ORDER-REF",
        idempotency_key=idempotency_key,
        amount=Decimal("250.00"),
        currency="INR",
    )

    db = SessionLocal()
    try:
        first_payment = IdempotencyService.get_or_create_payment_intent(
            db,
            payment_data,
            merchant_id=first_merchant_id,
        )
        second_payment = IdempotencyService.get_or_create_payment_intent(
            db,
            payment_data,
            merchant_id=second_merchant_id,
        )

        assert first_payment.id != second_payment.id
        assert first_payment.merchant_id == first_merchant_id
        assert second_payment.merchant_id == second_merchant_id
    finally:
        db.close()



def test_merchant_cannot_start_another_merchants_payment():
    owner_merchant_id = create_test_merchant()
    other_merchant_id = create_test_merchant()
    payment_data = PaymentIntentCreate(
        merchant_reference="OWNED-ORDER",
        idempotency_key="OWNERSHIP-" + uuid4().hex,
        amount=Decimal("175.00"),
        currency="INR",
    )

    db = SessionLocal()
    try:
        payment_intent = IdempotencyService.get_or_create_payment_intent(
            db,
            payment_data,
            merchant_id=owner_merchant_id,
        )

        with pytest.raises(PaymentIntentNotFoundError):
            TransactionOrchestratorService.start_transaction(
                db=db,
                payment_intent_id=payment_intent.id,
                provider="SIMULATOR",
                merchant_id=other_merchant_id,
            )
    finally:
        db.close()


def test_legacy_unscoped_key_cannot_be_reused():
    merchant_id = create_test_merchant()
    idempotency_key = "LEGACY-" + uuid4().hex

    db = SessionLocal()
    try:
        legacy_payment = PaymentIntent(
            merchant_reference="LEGACY-ORDER",
            idempotency_key=idempotency_key,
            amount=Decimal("90.00"),
            currency="INR",
            status="CREATED",
        )
        db.add(legacy_payment)
        db.commit()

        with pytest.raises(IdempotencyConflictError):
            IdempotencyService.get_or_create_payment_intent(
                db,
                PaymentIntentCreate(
                    merchant_reference="LEGACY-ORDER",
                    idempotency_key=idempotency_key,
                    amount=Decimal("90.00"),
                    currency="INR",
                ),
                merchant_id=merchant_id,
            )
    finally:
        db.close()
