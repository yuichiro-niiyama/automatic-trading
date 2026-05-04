"""add_max_positions_and_capital_allocation_to_bot_settings

Revision ID: 20260506_06
Revises: 20260506_05
Create Date: [MASKED_PHONE]
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '20260506_06'
down_revision: Union[str, None] = '20260506_05'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column('bot_settings', sa.Column('max_positions', sa.Integer(), nullable=False, server_default='0'))
    op.add_column('bot_settings', sa.Column('max_capital_per_symbol_pct', sa.Numeric(precision=5, scale=2), nullable=False, server_default='0'))


def downgrade() -> None:
    op.drop_column('bot_settings', 'max_capital_per_symbol_pct')
    op.drop_column('bot_settings', 'max_positions')
