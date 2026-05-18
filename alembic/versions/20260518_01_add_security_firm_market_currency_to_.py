"""add_security_firm_market_currency_to_bot_settings

Revision ID: 20260518_01
Revises: 20260517_03
Create Date: [MASKED_PHONE]:08:[MASKED_PHONE]
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '20260518_01'
down_revision: Union[str, None] = '20260517_03'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column('bot_settings', sa.Column(
        'security_firm', sa.String(length=20), nullable=False, server_default='',
        comment='証券会社（FUTUINC/FUTUJP等）。空文字の場合は環境変数にフォールバック'
    ))
    op.add_column('bot_settings', sa.Column(
        'market', sa.String(length=10), nullable=False, server_default='',
        comment='取引市場（US/JP等）。空文字の場合は環境変数にフォールバック'
    ))
    op.add_column('bot_settings', sa.Column(
        'currency', sa.String(length=10), nullable=False, server_default='',
        comment='通貨（USD/JPY等）。空文字の場合は security_firm から自動判定'
    ))


def downgrade() -> None:
    op.drop_column('bot_settings', 'currency')
    op.drop_column('bot_settings', 'market')
    op.drop_column('bot_settings', 'security_firm')
