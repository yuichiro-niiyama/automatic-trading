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
    trading_mode: Mapped[str] = mapped_column(String(10), nullable=False, default="paper")
    security_firm: Mapped[str] = mapped_column(String(20), nullable=False, default="", comment="証券会社（FUTUINC/FUTUJP等）。空文字の場合は環境変数にフォールバック")
    market: Mapped[str] = mapped_column(String(10), nullable=False, default="", comment="取引市場（US/JP等）。空文字の場合は環境変数にフォールバック")
    currency: Mapped[str] = mapped_column(String(10), nullable=False, default="", comment="通貨（USD/JPY等）。空文字の場合は security_firm から自動判定")
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    long_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, comment="信用買い（ロング）の有効/無効")
    short_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, comment="信用売り（ショート）の有効/無効")
    auto_start_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    auto_start_time: Mapped[str | None] = mapped_column(String(5), nullable=True)
    auto_end_time: Mapped[str | None] = mapped_column(String(5), nullable=True)
    auto_close_before_end: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    auto_close_minutes: Mapped[int] = mapped_column(Integer, nullable=False, default=5)
    base_capital: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False, default=Decimal("1000000.00"), comment="基準元本。損益計算の起点となる総資産額。入金時に更新する。")
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False
    )
