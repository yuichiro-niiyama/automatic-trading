import uuid
from datetime import datetime, timezone
from decimal import Decimal

from sqlalchemy import Boolean, DateTime, Integer, Numeric, String, UniqueConstraint
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class PaperPosition(Base):
    """模擬取引で内部記録するポジション。trading_mode 別に独立管理。"""

    __tablename__ = "paper_positions"
    __table_args__ = (
        UniqueConstraint("symbol", "trading_mode", name="uq_paper_positions_symbol_mode"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    symbol: Mapped[str] = mapped_column(String(20), nullable=False)
    trading_mode: Mapped[str] = mapped_column(String(10), nullable=False, default="paper")
    auto_trade_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, comment="自動売買対象に含めるか")
    qty: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    avg_cost_price: Mapped[Decimal] = mapped_column(Numeric(12, 4), nullable=False, default=Decimal("0"))
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc), nullable=False,
    )
