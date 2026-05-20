import uuid
from datetime import datetime, timezone

from sqlalchemy import Boolean, DateTime, String, UniqueConstraint
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class PaperPosition(Base):
    """銘柄別 auto_trade フラグ。ポジション数量は moomoo を正とする。"""

    __tablename__ = "paper_positions"
    __table_args__ = (
        UniqueConstraint("symbol", "trading_mode", name="uq_paper_positions_symbol_mode"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    symbol: Mapped[str] = mapped_column(String(20), nullable=False)
    trading_mode: Mapped[str] = mapped_column(String(10), nullable=False, default="paper")
    auto_trade_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc), nullable=False,
    )
