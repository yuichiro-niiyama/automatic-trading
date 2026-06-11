from typing import Optional

import uuid
from datetime import datetime, timezone
from decimal import Decimal

from sqlalchemy import Boolean, DateTime, Integer, Numeric, String
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class BotSetting(Base):
    """Bot の設定を保持するテーブル。リスク設定と取引モード（paper/live）を管理する。"""

    __tablename__ = "bot_settings"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    max_daily_loss: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False, default=Decimal("0"))
    take_profit_pct: Mapped[Decimal] = mapped_column(Numeric(5, 2), nullable=False, default=Decimal("0"), comment="信用買いの利確ライン(%)")
    stop_loss_pct: Mapped[Decimal] = mapped_column(Numeric(5, 2), nullable=False, default=Decimal("0"), comment="信用買いの損切ライン(%)")
    take_profit_pct_short: Mapped[Decimal] = mapped_column(Numeric(5, 2), nullable=False, default=Decimal("0"), comment="信用売りの利確ライン(%)")
    stop_loss_pct_short: Mapped[Decimal] = mapped_column(Numeric(5, 2), nullable=False, default=Decimal("0"), comment="信用売りの損切ライン(%)")
    max_positions: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    max_capital_per_symbol_pct: Mapped[Decimal] = mapped_column(Numeric(5, 2), nullable=False, default=Decimal("0"))
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    long_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, comment="信用買い（ロング）の有効/無効")
    short_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, comment="信用売り（ショート）の有効/無効")
    auto_start_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    auto_start_time: Mapped[Optional[str]] = mapped_column(String(5), nullable=True)
    auto_end_time: Mapped[Optional[str]] = mapped_column(String(5), nullable=True)
    auto_close_before_end: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    auto_close_minutes: Mapped[int] = mapped_column(Integer, nullable=False, default=5)
    base_capital: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False, default=Decimal("1000000.00"), comment="基準元本（USD）。運用資金上限。入金時に更新する。")
    entry_cooldown_after_stop_loss_min: Mapped[int] = mapped_column(
        Integer, nullable=False, default=45, comment="損切後の同一銘柄再エントリー抑制（分）。0 で無効。",
    )
    emergency_stop_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    emergency_stop_reason: Mapped[Optional[str]] = mapped_column(String(500), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False
    )
