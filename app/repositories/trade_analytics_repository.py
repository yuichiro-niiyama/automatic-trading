"""TradeAnalyticsEvent のデータアクセス。"""

from datetime import datetime
from typing import ClassVar

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.models.trade_analytics_event import TradeAnalyticsEvent
from app.repositories.base import BaseRepository


class TradeAnalyticsRepository(BaseRepository):
    """取引分析イベントのリポジトリ。"""

    _model_class: ClassVar[type] = TradeAnalyticsEvent

    def __init__(self, db: Session) -> None:
        super().__init__(db)

    def exists_by_idempotency_key(self, key: str) -> bool:
        """同一 idempotency_key のイベントが既にあれば True。"""
        return (
            self.db.query(TradeAnalyticsEvent.id)
            .filter(TradeAnalyticsEvent.idempotency_key == key)
            .first()
            is not None
        )

    def list_events(
        self,
        *,
        event_type: str | None = None,
        symbol: str | None = None,
        strategy_name: str | None = None,
        since: datetime | None = None,
        limit: int = 200,
    ) -> list[TradeAnalyticsEvent]:
        """条件付きでイベントを新しい順に取得する。"""
        q = self.db.query(TradeAnalyticsEvent)
        if event_type:
            q = q.filter(TradeAnalyticsEvent.event_type == event_type)
        if symbol:
            q = q.filter(TradeAnalyticsEvent.symbol == symbol)
        if strategy_name:
            q = q.filter(TradeAnalyticsEvent.strategy_name == strategy_name)
        if since:
            q = q.filter(TradeAnalyticsEvent.created_at >= since)
        return q.order_by(TradeAnalyticsEvent.created_at.desc()).limit(limit).all()

    def count_by_symbol_and_type(
        self,
        event_types: list[str],
        since: datetime | None = None,
    ) -> list[tuple[str | None, str, int]]:
        """銘柄×イベント種別の件数を集計する。"""
        q = (
            self.db.query(
                TradeAnalyticsEvent.symbol,
                TradeAnalyticsEvent.event_type,
                func.count(),
            )
            .filter(TradeAnalyticsEvent.event_type.in_(event_types))
            .group_by(TradeAnalyticsEvent.symbol, TradeAnalyticsEvent.event_type)
        )
        if since:
            q = q.filter(TradeAnalyticsEvent.created_at >= since)
        return [(row[0], row[1], row[2]) for row in q.all()]

    def count_by_strategy_and_type(
        self,
        event_types: list[str],
        since: datetime | None = None,
    ) -> list[tuple[str | None, str, int]]:
        """戦略名×イベント種別の件数を集計する。"""
        q = (
            self.db.query(
                TradeAnalyticsEvent.strategy_name,
                TradeAnalyticsEvent.event_type,
                func.count(),
            )
            .filter(TradeAnalyticsEvent.event_type.in_(event_types))
            .group_by(TradeAnalyticsEvent.strategy_name, TradeAnalyticsEvent.event_type)
        )
        if since:
            q = q.filter(TradeAnalyticsEvent.created_at >= since)
        return [(row[0], row[1], row[2]) for row in q.all()]

    def latest_entry_strategy_for_symbol(
        self,
        symbol: str,
        *,
        since: datetime | None = None,
    ) -> tuple[str | None, str | None]:
        """銘柄の直近 BUY 注文から戦略名を推定する（再起動後のフォールバック用）。"""
        q = (
            self.db.query(TradeAnalyticsEvent)
            .filter(
                TradeAnalyticsEvent.symbol == symbol,
                TradeAnalyticsEvent.event_type == "ORDER_CREATED",
                TradeAnalyticsEvent.side == "BUY",
                TradeAnalyticsEvent.strategy_name.isnot(None),
            )
            .order_by(TradeAnalyticsEvent.created_at.desc())
        )
        if since:
            q = q.filter(TradeAnalyticsEvent.created_at >= since)
        row = q.first()
        if row is None:
            return None, None
        return row.strategy_name, row.strategy_type
