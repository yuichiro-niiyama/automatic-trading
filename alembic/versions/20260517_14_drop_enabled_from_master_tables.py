"""Drop enabled column from strategy_configs and watchlist_items

Revision ID: 20260517_14
Revises: 20260517_13
Create Date: [MASKED_PHONE]:00:00
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op


revision: str = "20260517_14"
down_revision: Union[str, None] = "20260517_13"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.drop_column("strategy_configs", "enabled")
    op.drop_column("watchlist_items", "enabled")


def downgrade() -> None:
    op.add_column("watchlist_items", sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.text("true")))
    op.add_column("strategy_configs", sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.text("false")))
