"""Add idempotency_key to trade_analytics_events

Revision ID: 20260520_04
Revises: 20260520_03
Create Date: 2026-05-20 14:00:00
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "20260520_04"
down_revision: Union[str, None] = "20260520_03"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "trade_analytics_events",
        sa.Column("idempotency_key", sa.String(200), nullable=True),
    )
    op.create_index(
        "ix_trade_analytics_events_idempotency_key",
        "trade_analytics_events",
        ["idempotency_key"],
        unique=True,
        postgresql_where=sa.text("idempotency_key IS NOT NULL"),
    )


def downgrade() -> None:
    op.drop_index("ix_trade_analytics_events_idempotency_key", table_name="trade_analytics_events")
    op.drop_column("trade_analytics_events", "idempotency_key")
