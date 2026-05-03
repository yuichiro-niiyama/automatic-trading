"""add strategy_name column to orders

Revision ID: 20260506_05
Revises: 20260506_04
Create Date: [MASKED_PHONE]:00:00
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "20260506_05"
down_revision: Union[str, None] = "20260506_04"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "orders",
        sa.Column("strategy_name", sa.String(length=100), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("orders", "strategy_name")
