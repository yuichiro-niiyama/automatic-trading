"""Add trade_analytics_events for strategy tuning data collection

Revision ID: 20260520_03
Revises: 20260520_02
Create Date: 2026-05-20 12:00:00
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "20260520_03"
down_revision: Union[str, None] = "20260520_02"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "trade_analytics_events",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("event_type", sa.String(50), nullable=False),
        sa.Column("symbol", sa.String(20), nullable=True),
        sa.Column("strategy_name", sa.String(100), nullable=True),
        sa.Column("strategy_type", sa.String(50), nullable=True),
        sa.Column("signal", sa.String(10), nullable=True),
        sa.Column("side", sa.String(10), nullable=True),
        sa.Column("qty", sa.Numeric(14, 4), nullable=True),
        sa.Column("price", sa.Numeric(14, 4), nullable=True),
        sa.Column("change_pct", sa.Numeric(8, 2), nullable=True),
        sa.Column("score", sa.Numeric(5, 3), nullable=True),
        sa.Column("trading_mode", sa.String(10), nullable=True),
        sa.Column("broker_order_id", sa.String(50), nullable=True),
        sa.Column("message", sa.String(500), nullable=True),
        sa.Column("details", postgresql.JSONB(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("NOW()")),
    )
    op.create_index("ix_trade_analytics_events_event_type", "trade_analytics_events", ["event_type"])
    op.create_index("ix_trade_analytics_events_symbol", "trade_analytics_events", ["symbol"])
    op.create_index("ix_trade_analytics_events_strategy_name", "trade_analytics_events", ["strategy_name"])
    op.create_index("ix_trade_analytics_events_created_at", "trade_analytics_events", ["created_at"])


def downgrade() -> None:
    op.drop_table("trade_analytics_events")
