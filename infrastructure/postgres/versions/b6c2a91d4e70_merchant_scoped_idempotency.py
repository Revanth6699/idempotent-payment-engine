"""add merchant-scoped idempotency and request fingerprints

Revision ID: b6c2a91d4e70
Revises: c4f7a91e2b6d
Create Date: 2026-12-15 17:00:00
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "b6c2a91d4e70"
down_revision: Union[str, Sequence[str], None] = "c4f7a91e2b6d"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # Keep the new columns nullable so existing payment-intent rows remain
    # readable. New API-created rows always populate both values.
    op.add_column(
        "payment_intents",
        sa.Column("merchant_id", sa.Uuid(), nullable=True),
    )
    op.add_column(
        "payment_intents",
        sa.Column("request_fingerprint", sa.String(length=64), nullable=True),
    )
    op.create_foreign_key(
        "fk_payment_intents_merchant_id_users",
        "payment_intents",
        "users",
        ["merchant_id"],
        ["id"],
    )
    op.create_index(
        "ix_payment_intents_merchant_id",
        "payment_intents",
        ["merchant_id"],
        unique=False,
    )

    # Replace the previous global key constraint with a merchant-scoped one.
    op.drop_index(
        "ix_payment_intents_idempotency_key",
        table_name="payment_intents",
    )
    op.create_index(
        "ix_payment_intents_idempotency_key",
        "payment_intents",
        ["idempotency_key"],
        unique=False,
    )
    op.create_unique_constraint(
        "uq_payment_intents_merchant_idempotency",
        "payment_intents",
        ["merchant_id", "idempotency_key"],
    )


def downgrade() -> None:
    op.drop_constraint(
        "uq_payment_intents_merchant_idempotency",
        "payment_intents",
        type_="unique",
    )
    op.drop_index(
        "ix_payment_intents_idempotency_key",
        table_name="payment_intents",
    )
    # A downgrade to global uniqueness is only possible if no two merchants
    # have reused the same idempotency key.
    op.create_index(
        "ix_payment_intents_idempotency_key",
        "payment_intents",
        ["idempotency_key"],
        unique=True,
    )
    op.drop_index(
        "ix_payment_intents_merchant_id",
        table_name="payment_intents",
    )
    op.drop_constraint(
        "fk_payment_intents_merchant_id_users",
        "payment_intents",
        type_="foreignkey",
    )
    op.drop_column("payment_intents", "request_fingerprint")
    op.drop_column("payment_intents", "merchant_id")
