"""add_long_short_enabled

Revision ID: 20260509_08
Revises: 20260509_07
Create Date: [MASKED_PHONE]:30:[MASKED_PHONE]
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '20260509_08'
down_revision: Union[str, None] = '20260509_07'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column('bot_settings', sa.Column('long_enabled', sa.Boolean(), nullable=False, server_default=sa.text('true'), comment="信用買い（ロング）の有効/無効"))
    op.add_column('bot_settings', sa.Column('short_enabled', sa.Boolean(), nullable=False, server_default=sa.text('true'), comment="信用売り（ショート）の有効/無効"))


def downgrade() -> None:
    op.drop_column('bot_settings', 'short_enabled')
    op.drop_column('bot_settings', 'long_enabled')
