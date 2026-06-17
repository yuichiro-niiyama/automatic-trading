"""建玉エントリー関連の TradeAnalyticsEvent クエリ。TradeAnalyticsRepository から切り出した。"""

from datetime import datetime
from typing import TYPE_CHECKING, Optional

from sqlalchemy import and_, func, or_
from sqlalchemy.orm import Session

from app.models.trade_analytics_event import TradeAnalyticsEvent

if TYPE_CHECKING:
    from app.repositories.trade_analytics_repository import TradeAnalyticsRepository


class TradeAnalyticsEntryQueries:
    """建玉エントリー（ORDER_CREATED / ORDER_FILLED）の集計・照会を担当する。"""

    def __init__(self, owner: "TradeAnalyticsRepository") -> None:
        """Args:
            owner: 分析リポジトリファサード（db セッションへのアクセス用）。

        Returns:
            None。
        """
        self._owner = owner

    @property
    def db(self) -> Session:
        """親リポジトリの SQLAlchemy セッション。

        Returns:
            共有 DB セッション。
        """
        return self._owner.db

    @staticmethod
    def _is_entry_order_filter():
        """決済・買戻し約定を建玉エントリー集計から除外するフィルタ。

        Returns:
            SQLAlchemy フィルタ条件（close_reason なしかつ is_entry=True/未設定）。
        """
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
        )

    @staticmethod
    def _is_long_entry_filter():
        """ロング建玉エントリー（BUY・決済注文除く）。

        Returns:
            (_is_entry_order_filter, side==BUY) のフィルタタプル。
        """
        return (
            TradeAnalyticsEntryQueries._is_entry_order_filter(),
            TradeAnalyticsEvent.side == "BUY",
        )

    @staticmethod
    def _is_short_entry_filter():
        """ショート建玉エントリー（SELL・決済注文除く）。

        Returns:
            (_is_entry_order_filter, side==SELL) のフィルタタプル。
        """
        return (
            TradeAnalyticsEntryQueries._is_entry_order_filter(),
            TradeAnalyticsEvent.side == "SELL",
        )

    def count_entry_orders(
        self,
        *,
        since: Optional[datetime] = None,
        group_by: str = "symbol",
    ) -> list[tuple[Optional[str], int]]:
        """エントリー注文（ORDER_CREATED、決済注文除く）の件数を集計する。

        Args:
            since: この日時以降のみ集計。省略可。
            group_by: 集計軸。"symbol" または "strategy"。

        Returns:
            (group_key, count) のタプルリスト。
        """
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
        """エントリー約定（ORDER_FILLED、決済注文除く）の件数を集計する。

        Args:
            since: この日時以降のみ集計。省略可。
            group_by: 集計軸。"symbol" または "strategy"。

        Returns:
            (group_key, count) のタプルリスト。
        """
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
        """ロング建玉（BUY 約定）を古い順に返す。

        Args:
            since: この日時以降のみ。省略可。
            limit: 取得件数上限。デフォルト 500。

        Returns:
            created_at 昇順の TradeAnalyticsEvent リスト。
        """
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
        """ショート建玉（SELL 約定）を古い順に返す。

        Args:
            since: この日時以降のみ。省略可。
            limit: 取得件数上限。デフォルト 500。

        Returns:
            created_at 昇順の TradeAnalyticsEvent リスト。
        """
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
        """後方互換: ロング建玉約定のみ。

        Args:
            since: この日時以降のみ。省略可。
            limit: 取得件数上限。デフォルト 500。

        Returns:
            created_at 昇順のロング建玉約定イベントリスト。
        """
        return self.list_long_entry_fills_chronological(since=since, limit=limit)

    def count_short_entry_fills(
        self,
        *,
        since: Optional[datetime] = None,
        group_by: str = "symbol",
    ) -> list[tuple[Optional[str], int]]:
        """ショート建玉約定件数。

        Args:
            since: この日時以降のみ集計。省略可。
            group_by: 集計軸。"symbol" または "strategy"。

        Returns:
            (group_key, count) のタプルリスト。
        """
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
        """直近の建玉約定があるか（二重エントリー防止用）。

        Args:
            symbol: 銘柄コード。
            side: 売買方向（BUY / SELL）。
            within_seconds: 判定ウィンドウ秒数。デフォルト 120。

        Returns:
            ウィンドウ内に建玉約定があれば True。
        """
        from datetime import timedelta, timezone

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
        """直近の建玉注文（ORDER_CREATED・未決済）があるか。

        Args:
            symbol: 銘柄コード。
            side: 売買方向（BUY / SELL）。
            within_seconds: 判定ウィンドウ秒数。デフォルト 300。

        Returns:
            ウィンドウ内に建玉注文があれば True。
        """
        from datetime import timedelta, timezone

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
