"""Add strategy_sets with partial unique index on enabled=true

Revision ID: 20260517_12
Revises: 20260510_11
Create Date: [MASKED_PHONE]:00:00
"""

from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision: str = "20260517_12"
down_revision: Union[str, None] = "20260510_11"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "strategy_sets",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("name", sa.String(100), nullable=False),
        sa.Column("description", sa.String(500), nullable=True),
        sa.Column("enabled", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_strategy_sets_enabled", "strategy_sets", ["enabled"])
    op.execute(
        "CREATE UNIQUE INDEX uq_strategy_sets_enabled_true ON strategy_sets (enabled) WHERE enabled = true"
    )

    op.create_table(
        "strategy_set_strategies",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("strategy_set_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("strategy_config_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("parameter_overrides", postgresql.JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.ForeignKeyConstraint(
            ["strategy_set_id"], ["strategy_sets.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["strategy_config_id"], ["strategy_configs.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id"),
    )

    op.create_table(
        "strategy_set_symbols",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("strategy_set_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("symbol", sa.String(20), nullable=False),
        sa.Column("name", sa.String(100), nullable=False),
        sa.Column("market", sa.String(10), nullable=False, server_default=sa.text("'US'::varchar")),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.ForeignKeyConstraint(
            ["strategy_set_id"], ["strategy_sets.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id"),
    )


def downgrade() -> None:
    op.drop_table("strategy_set_symbols")
    op.drop_table("strategy_set_strategies")
    op.drop_table("strategy_sets")
