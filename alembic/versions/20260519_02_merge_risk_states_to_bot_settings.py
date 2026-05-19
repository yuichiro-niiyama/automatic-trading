"""merge risk_states into bot_settings

Revision ID: 20260519_02
Revises: 20260519_01
Create Date: [MASKED_PHONE]:00:00
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "20260519_02"
down_revision: Union[str, None] = "20260519_01"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("bot_settings", sa.Column("emergency_stop_active", sa.Boolean(), nullable=False, server_default=sa.text("false")))
    op.add_column("bot_settings", sa.Column("emergency_stop_reason", sa.String(length=500), nullable=True))
    op.drop_table("risk_states")


def downgrade() -> None:
    op.create_table(
        "risk_states",
        sa.Column("id", sa.dialects.postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column("emergency_stop_active", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("emergency_stop_reason", sa.String(length=500), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.drop_column("bot_settings", "emergency_stop_reason")
    op.drop_column("bot_settings", "emergency_stop_active")
