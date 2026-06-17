"""TradeAnalyticsEvent のデータアクセス。"""

from datetime import datetime
from typing import Optional, ClassVar

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.models.trade_analytics_event import TradeAnalyticsEvent
from app.repositories.base import BaseRepository
from app.repositories.trade_analytics_entry_queries import TradeAnalyticsEntryQueries


class TradeAnalyticsRepository(BaseRepository):
    """取引分析イベントのリポジトリ。"""

    _model_class: ClassVar[type] = TradeAnalyticsEvent

    def __init__(self, db: Session) -> None:
        """TradeAnalytics リポジトリを初期化する。

        Args:
            db: SQLAlchemy セッション。
        """
        super().__init__(db)
        self._entry = TradeAnalyticsEntryQueries(self)

    def exists_by_idempotency_key(self, key: str) -> bool:
        """同一 idempotency_key のイベントが既にあれば True。

        Args:
            key: 冪等性キー。

        Returns:
            既存イベントがある場合 True。
        """
        # id のみ SELECT して存在チェック（全カラム読み込みを避ける）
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
        """条件付きでイベントを新しい順に取得する。

        Args:
            event_type: イベント種別フィルタ。省略時は全種別。
            symbol: 銘柄フィルタ。省略時は全銘柄。
            strategy_name: 戦略名フィルタ。省略時は全戦略。
            since: この日時以降のイベントのみ。省略可。
            limit: 取得件数上限。デフォルト 200。

        Returns:
            created_at 降順の TradeAnalyticsEvent リスト。
        """
        q = self.db.query(TradeAnalyticsEvent)
        # 指定された各条件を AND で積み上げ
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
        """銘柄×イベント種別の件数を集計する。

        Args:
            event_types: 集計対象のイベント種別リスト。
            since: この日時以降のみ集計。省略可。

        Returns:
            (symbol, event_type, count) のタプルリスト。
        """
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
        """戦略名×イベント種別の件数を集計する。

        Args:
            event_types: 集計対象のイベント種別リスト。
            since: この日時以降のみ集計。省略可。

        Returns:
            (strategy_name, event_type, count) のタプルリスト。
        """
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
        """決済・買戻し約定を建玉エントリー集計から除外するフィルタ（EntryQueries へ委譲）。

        Returns:
            SQLAlchemy フィルタ条件。
        """
        return TradeAnalyticsEntryQueries._is_entry_order_filter()

    @staticmethod
    def _is_long_entry_filter():
        """ロング建玉エントリーフィルタ（EntryQueries へ委譲）。

        Returns:
            フィルタタプル。
        """
        return TradeAnalyticsEntryQueries._is_long_entry_filter()

    @staticmethod
    def _is_short_entry_filter():
        """ショート建玉エントリーフィルタ（EntryQueries へ委譲）。

        Returns:
            フィルタタプル。
        """
        return TradeAnalyticsEntryQueries._is_short_entry_filter()

    def count_entry_orders(self, **kwargs) -> list[tuple[Optional[str], int]]:
        """エントリー注文件数集計（TradeAnalyticsEntryQueries へ委譲）。"""
        return self._entry.count_entry_orders(**kwargs)

    def count_entry_fills(self, **kwargs) -> list[tuple[Optional[str], int]]:
        """エントリー約定件数集計（TradeAnalyticsEntryQueries へ委譲）。"""
        return self._entry.count_entry_fills(**kwargs)

    def list_long_entry_fills_chronological(self, **kwargs) -> list[TradeAnalyticsEvent]:
        """ロング建玉約定の時系列取得（TradeAnalyticsEntryQueries へ委譲）。"""
        return self._entry.list_long_entry_fills_chronological(**kwargs)

    def list_short_entry_fills_chronological(self, **kwargs) -> list[TradeAnalyticsEvent]:
        """ショート建玉約定の時系列取得（TradeAnalyticsEntryQueries へ委譲）。"""
        return self._entry.list_short_entry_fills_chronological(**kwargs)

    def list_entry_fills_chronological(self, **kwargs) -> list[TradeAnalyticsEvent]:
        """ロング建玉約定の時系列取得・後方互換（TradeAnalyticsEntryQueries へ委譲）。"""
        return self._entry.list_entry_fills_chronological(**kwargs)

    def count_short_entry_fills(self, **kwargs) -> list[tuple[Optional[str], int]]:
        """ショート建玉約定件数集計（TradeAnalyticsEntryQueries へ委譲）。"""
        return self._entry.count_short_entry_fills(**kwargs)

    def has_recent_entry_fill(self, symbol: str, side: str, **kwargs) -> bool:
        """直近建玉約定の有無（TradeAnalyticsEntryQueries へ委譲）。"""
        return self._entry.has_recent_entry_fill(symbol, side, **kwargs)

    def has_pending_entry_order(self, symbol: str, side: str, **kwargs) -> bool:
        """直近建玉注文の有無（TradeAnalyticsEntryQueries へ委譲）。"""
        return self._entry.has_pending_entry_order(symbol, side, **kwargs)

    def list_exit_events_chronological(
        self,
        *,
        since: Optional[datetime] = None,
        limit: int = 500,
    ) -> list[TradeAnalyticsEvent]:
        """決済イベントを古い順に返す（ラウンドトリップ突合用）。

        Args:
            since: この日時以降のみ。省略可。
            limit: 取得件数上限。デフォルト 500。

        Returns:
            created_at 昇順の決済イベントリスト。
        """
        exit_types = (
            "STOP_LOSS_TRIGGERED",
            "TAKE_PROFIT_TRIGGERED",
            "SESSION_CLOSE_TRIGGERED",
            "STRATEGY_EXIT_TRIGGERED",
        )
        # ラウンドトリップ突合は決済系イベントのみ時系列で取得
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
        """終場決済イベントを新しい順に返す。

        Args:
            since: この日時以降のみ。省略可。
            limit: 取得件数上限。デフォルト 50。

        Returns:
            created_at 降順の SESSION_CLOSE_TRIGGERED イベントリスト。
        """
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
        """取引台帳用（注文・決済のみ）を新しい順に返す。

        Args:
            since: この日時以降のみ。省略可。
            limit: 取得件数上限。デフォルト 100。

        Returns:
            created_at 降順の台帳対象イベントリスト。
        """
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
        """銘柄の直近損切イベント時刻を返す（クールダウン復元用）。

        Args:
            symbol: 銘柄コード。
            since: この日時以降のみ検索。省略可。

        Returns:
            直近 STOP_LOSS_TRIGGERED の created_at。存在しない場合 None。
        """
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
        """銘柄の直近損切イベントを返す。

        Args:
            symbol: 銘柄コード。
            since: この日時以降のみ検索。省略可。

        Returns:
            直近 STOP_LOSS_TRIGGERED イベント。存在しない場合 None。
        """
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
        """銘柄の直近建玉約定（ロング BUY / ショート SELL）から戦略名を推定する。

        Args:
            symbol: 銘柄コード。
            since: この日時以降のみ検索。省略可。
            before: この日時より前のみ検索。省略可。

        Returns:
            (strategy_name, strategy_type) のタプル。該当なしは (None, None)。
        """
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
        # ロング・ショートそれぞれ最新1件を取得し、より新しい方を採用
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

        Args:
            broker_order_ids: 削除対象のブローカー注文 ID リスト。

        Returns:
            削除した行数。ID リストが空の場合は 0。
        """
        if not broker_order_ids:
            return 0
        entry_filter = self._is_entry_order_filter()
        # エントリー注文ログのみ削除（close_reason 付き決済は残す）
        q = self.db.query(TradeAnalyticsEvent).filter(
            TradeAnalyticsEvent.broker_order_id.in_(broker_order_ids),
            TradeAnalyticsEvent.event_type.in_(("ORDER_CREATED", "ORDER_FILLED")),
            entry_filter,
        )
        removed = q.delete(synchronize_session=False)
        self.db.commit()
        return int(removed)
