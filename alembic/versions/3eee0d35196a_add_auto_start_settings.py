"""add_auto_start_settings

Revision ID: 3eee0d35196a
Revises: 20260506_06
Create Date: [MASKED_PHONE]:39:[MASKED_PHONE]
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '3eee0d35196a'
down_revision: Union[str, None] = '20260506_06'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column('bot_settings', sa.Column('auto_start_enabled', sa.Boolean(), nullable=False, server_default=sa.text('false')))
    op.add_column('bot_settings', sa.Column('auto_start_time', sa.String(length=5), nullable=True))
    op.add_column('bot_settings', sa.Column('auto_end_time', sa.String(length=5), nullable=True))
    op.add_column('bot_settings', sa.Column('auto_close_before_end', sa.Boolean(), nullable=False, server_default=sa.text('true')))
    op.add_column('bot_settings', sa.Column('auto_close_minutes', sa.Integer(), nullable=False, server_default=sa.text('5')))


def downgrade() -> None:
    op.drop_column('bot_settings', 'auto_close_minutes')
    op.drop_column('bot_settings', 'auto_close_before_end')
    op.drop_column('bot_settings', 'auto_end_time')
    op.drop_column('bot_settings', 'auto_start_time')
    op.drop_column('bot_settings', 'auto_start_enabled')
