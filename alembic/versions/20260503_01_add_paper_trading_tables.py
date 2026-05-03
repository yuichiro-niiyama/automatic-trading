"""extend orders for paper trading; add paper_positions table

Revision ID: 20260503_01
Revises: 20260501_01
Create Date: [MASKED_PHONE]:00:00
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "20260503_01"
down_revision: Union[str, None] = "20260501_01"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # orders テーブルに紙取引用カラムを追加
    op.add_column("orders", sa.Column("order_type", sa.String(length=20), nullable=False, server_default="MARKET"))
    op.add_column("orders", sa.Column("limit_price", sa.Numeric(12, 4), nullable=True))
    op.add_column("orders", sa.Column("filled_qty", sa.Integer(), nullable=False, server_default="0"))
    op.add_column("orders", sa.Column("filled_price", sa.Numeric(12, 4), nullable=True))
    op.add_column("orders", sa.Column("message", sa.String(length=500), nullable=True))
    op.add_column("orders", sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")))

    # paper_positions テーブルを新規作成
    op.create_table(
        "paper_positions",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column("symbol", sa.String(length=20), nullable=False, unique=True),
        sa.Column("qty", sa.Integer(), nullable=False, default=0),
        sa.Column("avg_cost_price", sa.Numeric(12, 4), nullable=False, default=0),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("paper_positions")
    op.drop_column("orders", "updated_at")
    op.drop_column("orders", "message")
    op.drop_column("orders", "filled_price")
    op.drop_column("orders", "filled_qty")
    op.drop_column("orders", "limit_price")
    op.drop_column("orders", "order_type")
