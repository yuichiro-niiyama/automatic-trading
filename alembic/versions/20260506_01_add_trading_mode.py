"""add trading_mode column to bot_settings

Revision ID: 20260506_01
Revises: 20260504_01
Create Date: [MASKED_PHONE]:00:00
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "20260506_01"
down_revision: Union[str, None] = "20260504_01"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "bot_settings",
        sa.Column("trading_mode", sa.String(length=10), nullable=False, server_default="paper"),
    )


def downgrade() -> None:
    op.drop_column("bot_settings", "trading_mode")
