"""add daily_pnls table

Revision ID: 20260506_04
Revises: 20260506_03
Create Date: [MASKED_PHONE]:00:00
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "20260506_04"
down_revision: Union[str, None] = "20260506_03"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "daily_pnls",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column("date", sa.Date(), nullable=False),
        sa.Column("realized_pl", sa.Numeric(12, 2), nullable=False, server_default="0"),
        sa.Column("unrealized_pl", sa.Numeric(12, 2), nullable=False, server_default="0"),
        sa.Column("total_pl", sa.Numeric(12, 2), nullable=False, server_default="0"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_unique_constraint("uq_daily_pnls_date", "daily_pnls", ["date"])


def downgrade() -> None:
    op.drop_table("daily_pnls")
