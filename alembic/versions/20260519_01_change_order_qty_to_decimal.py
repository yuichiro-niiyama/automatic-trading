"""change_order_qty_to_decimal

Revision ID: 20260519_01
Revises: 20260518_02
Create Date: [MASKED_PHONE]

orders テーブルの qty と filled_qty を Integer から Numeric(12,4) に変更。
小数点以下の数量（端株など）に対応するため。
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '20260519_01'
down_revision: Union[str, None] = '20260518_02'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table('orders') as batch_op:
        batch_op.alter_column('qty',
            existing_type=sa.Integer(),
            type_=sa.Numeric(12, 4),
            existing_nullable=False)
        batch_op.alter_column('filled_qty',
            existing_type=sa.Integer(),
            type_=sa.Numeric(12, 4),
            existing_nullable=False,
            existing_server_default='0')


def downgrade() -> None:
    with op.batch_alter_table('orders') as batch_op:
        batch_op.alter_column('qty',
            existing_type=sa.Numeric(12, 4),
            type_=sa.Integer(),
            existing_nullable=False)
        batch_op.alter_column('filled_qty',
            existing_type=sa.Numeric(12, 4),
            type_=sa.Integer(),
            existing_nullable=False,
            existing_server_default='0')
