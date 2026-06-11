"""チューニング用の取引分析イベントモデル。"""

from typing import Optional

import uuid
from datetime import datetime, timezone
from decimal import Decimal

from sqlalchemy import DateTime, Numeric, String
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class TradeAnalyticsEvent(Base):
    """戦略・銘柄チューニング用のイベントログ。取引ループから継続的に蓄積する。"""

    __tablename__ = "trade_analytics_events"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    event_type: Mapped[str] = mapped_column(String(50), nullable=False, index=True)
    symbol: Mapped[Optional[str]] = mapped_column(String(20), nullable=True, index=True)
    strategy_name: Mapped[Optional[str]] = mapped_column(String(100), nullable=True, index=True)
    strategy_type: Mapped[Optional[str]] = mapped_column(String(50), nullable=True)
    signal: Mapped[Optional[str]] = mapped_column(String(10), nullable=True)
    side: Mapped[Optional[str]] = mapped_column(String(10), nullable=True)
    qty: Mapped[Optional[Decimal]] = mapped_column(Numeric(14, 4), nullable=True)
    price: Mapped[Optional[Decimal]] = mapped_column(Numeric(14, 4), nullable=True)
    change_pct: Mapped[Optional[Decimal]] = mapped_column(Numeric(8, 2), nullable=True)
    score: Mapped[Optional[Decimal]] = mapped_column(Numeric(5, 3), nullable=True)
    trading_mode: Mapped[Optional[str]] = mapped_column(String(10), nullable=True)
    broker_order_id: Mapped[Optional[str]] = mapped_column(String(50), nullable=True)
    idempotency_key: Mapped[Optional[str]] = mapped_column(String(200), nullable=True, unique=True)
    message: Mapped[Optional[str]] = mapped_column(String(500), nullable=True)
    details: Mapped[Optional[dict]] = mapped_column(JSONB, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        nullable=False,
        index=True,
    )
