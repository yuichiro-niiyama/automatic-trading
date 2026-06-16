"""TradeAnalyticsEvent のデータアクセス。"""

from datetime import datetime
from typing import Optional, ClassVar

from sqlalchemy import and_, func, or_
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
        event_type: Optional[str] = None,
        symbol: Optional[str] = None,
        strategy_name: Optional[str] = None,
        since: Optional[datetime] = None,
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
        since: Optional[datetime] = None,
    ) -> list[tuple[Optional[str], str, int]]:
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
        since: Optional[datetime] = None,
    ) -> list[tuple[Optional[str], str, int]]:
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

    @staticmethod
    def _is_entry_order_filter():
        """決済・買戻し約定を建玉エントリー集計から除外するフィルタ。"""
        return and_(
            or_(
                TradeAnalyticsEvent.details.is_(None),
                TradeAnalyticsEvent.details["close_reason"].is_(None),
            ),
            or_(
                TradeAnalyticsEvent.details.is_(None),
                TradeAnalyticsEvent.details["is_entry"].is_(None),
                TradeAnalyticsEvent.details["is_entry"].as_boolean().is_(True),
            ),
            or_(
                TradeAnalyticsEvent.details.is_(None),
                TradeAnalyticsEvent.details["position_intent"].is_(None),
                TradeAnalyticsEvent.details["position_intent"].astext.in_(
                    ["open_long", "open_short"],
                ),
            ),
        )

    @staticmethod
    def _is_long_entry_filter():
        """ロング建玉エントリー（BUY・決済注文除く）。"""
        return (
            TradeAnalyticsRepository._is_entry_order_filter(),
            TradeAnalyticsEvent.side == "BUY",
        )

    @staticmethod
    def _is_short_entry_filter():
        """ショート建玉エントリー（SELL・決済注文除く）。"""
        return (
            TradeAnalyticsRepository._is_entry_order_filter(),
            TradeAnalyticsEvent.side == "SELL",
        )

    def count_entry_orders(
        self,
        *,
        since: Optional[datetime] = None,
        group_by: str = "symbol",
    ) -> list[tuple[Optional[str], int]]:
        """エントリー注文（ORDER_CREATED、決済注文除く）の件数を集計する。"""
        column = (
            TradeAnalyticsEvent.symbol if group_by == "symbol" else TradeAnalyticsEvent.strategy_name
        )
        q = (
            self.db.query(column, func.count())
            .filter(
                TradeAnalyticsEvent.event_type == "ORDER_CREATED",
                *self._is_long_entry_filter(),
            )
            .group_by(column)
        )
        if since:
            q = q.filter(TradeAnalyticsEvent.created_at >= since)
        return [(row[0], row[1]) for row in q.all()]

    def count_entry_fills(
        self,
        *,
        since: Optional[datetime] = None,
        group_by: str = "symbol",
    ) -> list[tuple[Optional[str], int]]:
        """エントリー約定（ORDER_FILLED、決済注文除く）の件数を集計する。"""
        column = (
            TradeAnalyticsEvent.symbol if group_by == "symbol" else TradeAnalyticsEvent.strategy_name
        )
        q = (
            self.db.query(column, func.count())
            .filter(
                TradeAnalyticsEvent.event_type == "ORDER_FILLED",
                *self._is_long_entry_filter(),
            )
            .group_by(column)
        )
        if since:
            q = q.filter(TradeAnalyticsEvent.created_at >= since)
        return [(row[0], row[1]) for row in q.all()]

    def list_long_entry_fills_chronological(
        self,
        *,
        since: Optional[datetime] = None,
        limit: int = 500,
    ) -> list[TradeAnalyticsEvent]:
        """ロング建玉（BUY 約定）を古い順に返す。"""
        q = (
            self.db.query(TradeAnalyticsEvent)
            .filter(
                TradeAnalyticsEvent.event_type == "ORDER_FILLED",
                *self._is_long_entry_filter(),
            )
        )
        if since:
            q = q.filter(TradeAnalyticsEvent.created_at >= since)
        return q.order_by(TradeAnalyticsEvent.created_at.asc()).limit(limit).all()

    def list_short_entry_fills_chronological(
        self,
        *,
        since: Optional[datetime] = None,
        limit: int = 500,
    ) -> list[TradeAnalyticsEvent]:
        """ショート建玉（SELL 約定）を古い順に返す。"""
        q = (
            self.db.query(TradeAnalyticsEvent)
            .filter(
                TradeAnalyticsEvent.event_type == "ORDER_FILLED",
                *self._is_short_entry_filter(),
            )
        )
        if since:
            q = q.filter(TradeAnalyticsEvent.created_at >= since)
        return q.order_by(TradeAnalyticsEvent.created_at.asc()).limit(limit).all()

    def list_entry_fills_chronological(
        self,
        *,
        since: Optional[datetime] = None,
        limit: int = 500,
    ) -> list[TradeAnalyticsEvent]:
        """後方互換: ロング建玉約定のみ。"""
        return self.list_long_entry_fills_chronological(since=since, limit=limit)

    def count_short_entry_fills(
        self,
        *,
        since: Optional[datetime] = None,
        group_by: str = "symbol",
    ) -> list[tuple[Optional[str], int]]:
        """ショート建玉約定件数。"""
        column = (
            TradeAnalyticsEvent.symbol if group_by == "symbol" else TradeAnalyticsEvent.strategy_name
        )
        q = (
            self.db.query(column, func.count())
            .filter(
                TradeAnalyticsEvent.event_type == "ORDER_FILLED",
                *self._is_short_entry_filter(),
            )
            .group_by(column)
        )
        if since:
            q = q.filter(TradeAnalyticsEvent.created_at >= since)
        return [(row[0], row[1]) for row in q.all()]

    def has_recent_entry_fill(
        self,
        symbol: str,
        side: str,
        *,
        within_seconds: int = 120,
    ) -> bool:
        """直近の建玉約定があるか（二重エントリー防止用）。"""
        from datetime import datetime, timedelta, timezone

        since = datetime.now(timezone.utc) - timedelta(seconds=max(within_seconds, 1))
        filters = (
            TradeAnalyticsEvent.symbol == symbol,
            TradeAnalyticsEvent.event_type == "ORDER_FILLED",
            TradeAnalyticsEvent.side == side.upper(),
            TradeAnalyticsEvent.created_at >= since,
            *self._is_entry_order_filter(),
        )
        return (
            self.db.query(TradeAnalyticsEvent.id)
            .filter(*filters)
            .limit(1)
            .first()
            is not None
        )

    def has_pending_entry_order(
        self,
        symbol: str,
        side: str,
        *,
        within_seconds: int = 300,
    ) -> bool:
        """直近の建玉注文（ORDER_CREATED・未決済）があるか。"""
        from datetime import datetime, timedelta, timezone

        since = datetime.now(timezone.utc) - timedelta(seconds=max(within_seconds, 1))
        filters = (
            TradeAnalyticsEvent.symbol == symbol,
            TradeAnalyticsEvent.event_type == "ORDER_CREATED",
            TradeAnalyticsEvent.side == side.upper(),
            TradeAnalyticsEvent.created_at >= since,
            *self._is_entry_order_filter(),
        )
        return (
            self.db.query(TradeAnalyticsEvent.id)
            .filter(*filters)
            .limit(1)
            .first()
            is not None
        )

    def list_exit_events_chronological(
        self,
        *,
        since: Optional[datetime] = None,
        limit: int = 500,
    ) -> list[TradeAnalyticsEvent]:
        """決済イベントを古い順に返す（ラウンドトリップ突合用）。"""
        exit_types = (
            "STOP_LOSS_TRIGGERED",
            "TAKE_PROFIT_TRIGGERED",
            "SESSION_CLOSE_TRIGGERED",
            "STRATEGY_EXIT_TRIGGERED",
        )
        q = self.db.query(TradeAnalyticsEvent).filter(
            TradeAnalyticsEvent.event_type.in_(exit_types),
        )
        if since:
            q = q.filter(TradeAnalyticsEvent.created_at >= since)
        return q.order_by(TradeAnalyticsEvent.created_at.asc()).limit(limit).all()

    def list_session_closes(
        self,
        *,
        since: Optional[datetime] = None,
        limit: int = 50,
    ) -> list[TradeAnalyticsEvent]:
        """終場決済イベントを新しい順に返す。"""
        q = self.db.query(TradeAnalyticsEvent).filter(
            TradeAnalyticsEvent.event_type == "SESSION_CLOSE_TRIGGERED",
        )
        if since:
            q = q.filter(TradeAnalyticsEvent.created_at >= since)
        return q.order_by(TradeAnalyticsEvent.created_at.desc()).limit(limit).all()

    def list_trade_ledger_events(
        self,
        *,
        since: Optional[datetime] = None,
        limit: int = 100,
    ) -> list[TradeAnalyticsEvent]:
        """取引台帳用（注文・決済のみ）を新しい順に返す。"""
        ledger_types = (
            "ORDER_CREATED",
            "ORDER_FILLED",
            "STOP_LOSS_TRIGGERED",
            "TAKE_PROFIT_TRIGGERED",
            "SESSION_CLOSE_TRIGGERED",
            "STRATEGY_EXIT_TRIGGERED",
        )
        q = self.db.query(TradeAnalyticsEvent).filter(
            TradeAnalyticsEvent.event_type.in_(ledger_types),
        )
        if since:
            q = q.filter(TradeAnalyticsEvent.created_at >= since)
        return q.order_by(TradeAnalyticsEvent.created_at.desc()).limit(limit).all()

    def latest_stop_loss_at(
        self,
        symbol: str,
        *,
        since: Optional[datetime] = None,
    ) -> Optional[datetime]:
        """銘柄の直近損切イベント時刻を返す（クールダウン復元用）。"""
        q = (
            self.db.query(TradeAnalyticsEvent.created_at)
            .filter(
                TradeAnalyticsEvent.symbol == symbol,
                TradeAnalyticsEvent.event_type == "STOP_LOSS_TRIGGERED",
            )
            .order_by(TradeAnalyticsEvent.created_at.desc())
        )
        if since:
            q = q.filter(TradeAnalyticsEvent.created_at >= since)
        row = q.first()
        return row[0] if row else None

    def latest_stop_loss_event(
        self,
        symbol: str,
        *,
        since: Optional[datetime] = None,
    ) -> Optional[TradeAnalyticsEvent]:
        """銘柄の直近損切イベントを返す。"""
        q = (
            self.db.query(TradeAnalyticsEvent)
            .filter(
                TradeAnalyticsEvent.symbol == symbol,
                TradeAnalyticsEvent.event_type == "STOP_LOSS_TRIGGERED",
            )
            .order_by(TradeAnalyticsEvent.created_at.desc())
        )
        if since:
            q = q.filter(TradeAnalyticsEvent.created_at >= since)
        return q.first()

    def latest_entry_strategy_for_symbol(
        self,
        symbol: str,
        *,
        since: Optional[datetime] = None,
        before: Optional[datetime] = None,
    ) -> tuple[Optional[str], Optional[str]]:
        """銘柄の直近建玉約定（ロング BUY / ショート SELL）から戦略名を推定する。"""
        long_q = (
            self.db.query(TradeAnalyticsEvent)
            .filter(
                TradeAnalyticsEvent.symbol == symbol,
                TradeAnalyticsEvent.event_type == "ORDER_FILLED",
                TradeAnalyticsEvent.strategy_name.isnot(None),
                *self._is_long_entry_filter(),
            )
        )
        short_q = (
            self.db.query(TradeAnalyticsEvent)
            .filter(
                TradeAnalyticsEvent.symbol == symbol,
                TradeAnalyticsEvent.event_type == "ORDER_FILLED",
                TradeAnalyticsEvent.strategy_name.isnot(None),
                *self._is_short_entry_filter(),
            )
        )
        if since:
            long_q = long_q.filter(TradeAnalyticsEvent.created_at >= since)
            short_q = short_q.filter(TradeAnalyticsEvent.created_at >= since)
        if before is not None:
            long_q = long_q.filter(TradeAnalyticsEvent.created_at < before)
            short_q = short_q.filter(TradeAnalyticsEvent.created_at < before)
        candidates = [
            *long_q.order_by(TradeAnalyticsEvent.created_at.desc()).limit(1).all(),
            *short_q.order_by(TradeAnalyticsEvent.created_at.desc()).limit(1).all(),
        ]
        if not candidates:
            return None, None
        row = max(candidates, key=lambda e: e.created_at)
        return row.strategy_name, row.strategy_type

    def delete_entry_order_events_by_broker_order_ids(self, broker_order_ids: list[str]) -> int:
        """幽霊建玉ログ（ORDER_CREATED / ORDER_FILLED のエントリー注文）を削除する。

        決済注文（close_reason 付き）は削除しない。
        """
        if not broker_order_ids:
            return 0
        entry_filter = self._is_entry_order_filter()
        q = self.db.query(TradeAnalyticsEvent).filter(
            TradeAnalyticsEvent.broker_order_id.in_(broker_order_ids),
            TradeAnalyticsEvent.event_type.in_(("ORDER_CREATED", "ORDER_FILLED")),
            entry_filter,
        )
        removed = q.delete(synchronize_session=False)
        self.db.commit()
        return int(removed)
