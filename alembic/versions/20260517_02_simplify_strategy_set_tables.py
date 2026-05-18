"""Simplify strategy_set tables: remove parameter_overrides, use watchlist_item_id FK

Revision ID: 20260517_02
Revises: 20260517_01
Create Date: [MASKED_PHONE]:00:00
"""

from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision: str = "20260517_02"
down_revision: Union[str, None] = "20260517_01"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # 旧テーブルを削除して再作成（データが入る前の前提）
    op.drop_table("strategy_set_symbols")
    op.drop_table("strategy_set_strategies")

    op.create_table(
        "strategy_set_strategies",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("strategy_set_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("strategy_config_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.ForeignKeyConstraint(["strategy_set_id"], ["strategy_sets.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["strategy_config_id"], ["strategy_configs.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )

    op.create_table(
        "strategy_set_symbols",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("strategy_set_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("watchlist_item_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.ForeignKeyConstraint(["strategy_set_id"], ["strategy_sets.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["watchlist_item_id"], ["watchlist_items.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )


def downgrade() -> None:
    op.drop_table("strategy_set_symbols")
    op.drop_table("strategy_set_strategies")

    # 旧スキーマに戻す
    op.create_table(
        "strategy_set_strategies",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("strategy_set_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("strategy_config_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("parameter_overrides", postgresql.JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.ForeignKeyConstraint(["strategy_set_id"], ["strategy_sets.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["strategy_config_id"], ["strategy_configs.id"], ondelete="CASCADE"),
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
        sa.ForeignKeyConstraint(["strategy_set_id"], ["strategy_sets.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
