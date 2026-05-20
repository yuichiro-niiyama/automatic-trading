"""slim paper_positions to auto_trade flags only

Revision ID: 20260520_02
Revises: 20260520_01
Create Date: 2026-05-20 00:00:01
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "20260520_02"
down_revision: Union[str, None] = "20260520_01"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.drop_column("paper_positions", "qty")
    op.drop_column("paper_positions", "avg_cost_price")


def downgrade() -> None:
    op.add_column(
        "paper_positions",
        sa.Column("avg_cost_price", sa.Numeric(12, 4), nullable=False, server_default=sa.text("0")),
    )
    op.add_column(
        "paper_positions",
        sa.Column("qty", sa.Integer(), nullable=False, server_default=sa.text("0")),
    )
