from typing import Optional

import uuid
from datetime import datetime, timezone

from sqlalchemy import Boolean, DateTime, ForeignKey, String, text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base


class StrategySet(Base):
    """戦略と監視銘柄を束ねるセット。同時に1つのみ有効化可能。"""

    __tablename__ = "strategy_sets"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    description: Mapped[Optional[str]] = mapped_column(String(500), nullable=True)
    enabled: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        server_default=text("false"),
        index=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False
    )

    strategies: Mapped[list["StrategySetStrategy"]] = relationship(
        "StrategySetStrategy", back_populates="strategy_set", cascade="all, delete-orphan"
    )
    symbols: Mapped[list["StrategySetSymbol"]] = relationship(
        "StrategySetSymbol", back_populates="strategy_set", cascade="all, delete-orphan"
    )


class StrategySetStrategy(Base):
    """戦略セットに紐づく戦略。マスタの StrategyConfig をそのまま参照。"""

    __tablename__ = "strategy_set_strategies"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    strategy_set_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("strategy_sets.id", ondelete="CASCADE"), nullable=False
    )
    strategy_config_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("strategy_configs.id", ondelete="CASCADE"), nullable=False
    )
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)

    strategy_set: Mapped["StrategySet"] = relationship("StrategySet", back_populates="strategies")
    strategy_config: Mapped["StrategyConfig"] = relationship("StrategyConfig")


class StrategySetSymbol(Base):
    """戦略セットに紐づく監視銘柄。マスタの WatchlistItem を参照。"""

    __tablename__ = "strategy_set_symbols"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    strategy_set_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("strategy_sets.id", ondelete="CASCADE"), nullable=False
    )
    watchlist_item_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("watchlist_items.id", ondelete="CASCADE"), nullable=False
    )
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)

    strategy_set: Mapped["StrategySet"] = relationship("StrategySet", back_populates="symbols")
    watchlist_item: Mapped["WatchlistItem"] = relationship("WatchlistItem")
