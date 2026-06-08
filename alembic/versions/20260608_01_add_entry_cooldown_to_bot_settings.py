"""bot_settings に損切後クールダウン（分）を追加

Revision ID: 20260608_01
Revises: 20260520_04
Create Date: 2026-06-08
"""

from alembic import op
import sqlalchemy as sa

revision = "20260608_01"
down_revision = "20260520_04"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "bot_settings",
        sa.Column(
            "entry_cooldown_after_stop_loss_min",
            sa.Integer(),
            nullable=False,
            server_default="45",
            comment="損切後の同一銘柄再エントリー抑制（分）。0 で無効。",
        ),
    )


def downgrade() -> None:
    op.drop_column("bot_settings", "entry_cooldown_after_stop_loss_min")
