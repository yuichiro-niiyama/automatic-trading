"""add_auto_trade_enabled_to_paper_positions

Revision ID: 20260510_02
Revises: 20260510_01
Create Date: 2026-05-10 10:00:00.000000
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "20260510_02"
down_revision: Union[str, None] = "20260510_01"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "paper_positions",
        sa.Column(
            "auto_trade_enabled",
            sa.Boolean(),
            nullable=False,
            server_default=sa.true(),
            comment="自動売買対象に含めるか",
        ),
    )


def downgrade() -> None:
    op.drop_column("paper_positions", "auto_trade_enabled")
