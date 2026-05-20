"""drop orders table

Revision ID: 20260520_01
Revises: 20260519_03
Create Date: 2026-05-20 00:00:00
"""

from typing import Sequence, Union

from alembic import op

revision: str = "20260520_01"
down_revision: Union[str, None] = "20260519_03"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.drop_table("orders")


def downgrade() -> None:
    import sqlalchemy as sa

    op.create_table(
        "orders",
        sa.Column("id", sa.dialects.postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column("broker_order_id", sa.String(length=100), nullable=True),
        sa.Column("idempotency_key", sa.String(length=100), nullable=True),
        sa.Column("strategy_name", sa.String(length=100), nullable=True),
        sa.Column("trading_mode", sa.String(length=10), nullable=False, server_default=sa.text("'paper'")),
        sa.Column("symbol", sa.String(length=20), nullable=False),
        sa.Column("side", sa.String(length=10), nullable=False),
        sa.Column("order_type", sa.String(length=20), nullable=False, server_default=sa.text("'MARKET'")),
        sa.Column("qty", sa.Numeric(12, 4), nullable=False),
        sa.Column("price", sa.Numeric(12, 4), nullable=True),
        sa.Column("limit_price", sa.Numeric(12, 4), nullable=True),
        sa.Column("filled_qty", sa.Numeric(12, 4), nullable=False, server_default=sa.text("0")),
        sa.Column("filled_price", sa.Numeric(12, 4), nullable=True),
        sa.Column("status", sa.String(length=20), nullable=False, server_default=sa.text("'PENDING'")),
        sa.Column("message", sa.String(length=500), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
