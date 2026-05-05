"""add_short_sl_tp_settings

Revision ID: 20260509_07
Revises: 3eee0d35196a
Create Date: [MASKED_PHONE]:00:[MASKED_PHONE]
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '20260509_07'
down_revision: Union[str, None] = '3eee0d35196a'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column('bot_settings', sa.Column('take_profit_pct_short', sa.Numeric(5, 2), nullable=False, server_default=sa.text('0'), comment="信用売りの利確ライン(%)"))
    op.add_column('bot_settings', sa.Column('stop_loss_pct_short', sa.Numeric(5, 2), nullable=False, server_default=sa.text('0'), comment="信用売りの損切ライン(%)"))


def downgrade() -> None:
    op.drop_column('bot_settings', 'stop_loss_pct_short')
    op.drop_column('bot_settings', 'take_profit_pct_short')
