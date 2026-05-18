"""create_system_settings_table

Revision ID: 20260518_02
Revises: 20260518_01
Create Date: [MASKED_PHONE]

bot_settings から system_settings を分離:
- system_settings テーブル新規作成（trading_mode, security_firm, market, currency, allowed_order_types）
- 既存の bot_settings 最終行からデータを移行
- bot_settings から4カラム（trading_mode, security_firm, market, currency）を削除
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = '20260518_02'
down_revision: Union[str, None] = '20260518_01'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # 1. system_settings テーブル作成
    op.create_table(
        'system_settings',
        sa.Column('id', postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column('trading_mode', sa.String(length=10), nullable=False, server_default='paper',
                  comment='取引モード（paper/live）。空文字の場合は環境変数にフォールバック'),
        sa.Column('security_firm', sa.String(length=20), nullable=False, server_default='',
                  comment='証券会社（FUTUINC/FUTUJP等）。空文字の場合は環境変数にフォールバック'),
        sa.Column('market', sa.String(length=10), nullable=False, server_default='',
                  comment='取引市場（US/JP等）。空文字の場合は環境変数にフォールバック'),
        sa.Column('currency', sa.String(length=10), nullable=False, server_default='',
                  comment='通貨（USD/JPY等）。空文字の場合は security_firm から自動判定'),
        sa.Column('allowed_order_types', sa.String(length=50), nullable=False, server_default='',
                  comment='許可注文種別（カンマ区切り）。空文字の場合は環境変数にフォールバック'),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False,
                  server_default=sa.func.now()),
    )

    # 2. bot_settings の最終行からデータを system_settings へ移行
    conn = op.get_bind()
    latest = conn.execute(
        sa.text(
            "SELECT trading_mode, security_firm, market, currency "
            "FROM bot_settings ORDER BY updated_at DESC LIMIT 1"
        )
    ).fetchone()

    if latest:
        conn.execute(
            sa.text(
                "INSERT INTO system_settings "
                "(id, trading_mode, security_firm, market, currency, allowed_order_types, updated_at) "
                "VALUES (gen_random_uuid(), :mode, :firm, :market, :currency, '', NOW())"
            ),
            {
                "mode": latest[0] or "paper",
                "firm": latest[1] or "",
                "market": latest[2] or "",
                "currency": latest[3] or "",
            },
        )

    # 3. bot_settings から4カラムを削除
    with op.batch_alter_table('bot_settings') as batch_op:
        batch_op.drop_column('currency')
        batch_op.drop_column('market')
        batch_op.drop_column('security_firm')
        batch_op.drop_column('trading_mode')


def downgrade() -> None:
    # bot_settings にカラムを戻す
    op.add_column('bot_settings', sa.Column(
        'trading_mode', sa.String(length=10), nullable=False, server_default='paper'
    ))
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

    # system_settings から bot_settings へデータを戻す
    conn = op.get_bind()
    latest = conn.execute(
        sa.text(
            "SELECT trading_mode, security_firm, market, currency "
            "FROM system_settings ORDER BY updated_at DESC LIMIT 1"
        )
    ).fetchone()

    if latest:
        conn.execute(
            sa.text(
                "UPDATE bot_settings SET "
                "trading_mode = :mode, security_firm = :firm, "
                "market = :market, currency = :currency "
                "WHERE id = (SELECT id FROM bot_settings ORDER BY updated_at DESC LIMIT 1)"
            ),
            {
                "mode": latest[0],
                "firm": latest[1],
                "market": latest[2],
                "currency": latest[3],
            },
        )

    # system_settings テーブル削除
    op.drop_table('system_settings')
