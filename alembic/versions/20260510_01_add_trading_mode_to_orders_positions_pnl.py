"""add_trading_mode_to_orders_positions_pnl

Revision ID: 20260510_01
Revises: 20260509_02
Create Date: [MASKED_PHONE]:00:[MASKED_PHONE]
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = '20260510_01'
down_revision: Union[str, None] = '20260509_02'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column('orders', sa.Column('trading_mode', sa.String(10), nullable=False, server_default='paper', comment="paper or live"))
    op.add_column('paper_positions', sa.Column('trading_mode', sa.String(10), nullable=False, server_default='paper', comment="paper or live"))
    op.add_column('daily_pnls', sa.Column('trading_mode', sa.String(10), nullable=False, server_default='paper', comment="paper or live"))
    # daily_pnls.date の単一ユニーク制約を (date, trading_mode) の複合制約に変更
    op.drop_constraint('uq_daily_pnls_date', 'daily_pnls', type_='unique')
    op.create_unique_constraint('uq_daily_pnls_date_mode', 'daily_pnls', ['date', 'trading_mode'])
    # paper_positions.symbol の単一ユニーク制約を (symbol, trading_mode) の複合制約に変更
    op.drop_constraint('paper_positions_symbol_key', 'paper_positions', type_='unique')
    op.create_unique_constraint('uq_paper_positions_symbol_mode', 'paper_positions', ['symbol', 'trading_mode'])


def downgrade() -> None:
    op.drop_constraint('uq_paper_positions_symbol_mode', 'paper_positions', type_='unique')
    op.create_unique_constraint('paper_positions_symbol_key', 'paper_positions', ['symbol'])
    op.drop_constraint('uq_daily_pnls_date_mode', 'daily_pnls', type_='unique')
    op.create_unique_constraint('uq_daily_pnls_date', 'daily_pnls', ['date'])
    op.drop_column('daily_pnls', 'trading_mode')
    op.drop_column('paper_positions', 'trading_mode')
    op.drop_column('orders', 'trading_mode')
