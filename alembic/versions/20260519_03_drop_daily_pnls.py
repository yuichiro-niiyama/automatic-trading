"""drop daily_pnls table

Revision ID: 20260519_03
Revises: 20260519_02
Create Date: [MASKED_PHONE]:00:00
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "20260519_03"
down_revision: Union[str, None] = "20260519_02"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.drop_table("daily_pnls")


def downgrade() -> None:
    op.create_table(
        "daily_pnls",
        sa.Column("id", sa.dialects.postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column("date", sa.Date(), nullable=False),
        sa.Column("trading_mode", sa.String(10), nullable=False, server_default=sa.text("'paper'")),
        sa.Column("realized_pl", sa.Numeric(12, 2), nullable=False, server_default=sa.text("0")),
        sa.Column("unrealized_pl", sa.Numeric(12, 2), nullable=False, server_default=sa.text("0")),
        sa.Column("total_pl", sa.Numeric(12, 2), nullable=False, server_default=sa.text("0")),
        sa.Column("total_assets", sa.Numeric(14, 2), nullable=True),
        sa.Column("total_trades", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("winning_trades", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("date", "trading_mode", name="uq_daily_pnls_date_mode"),
    )
