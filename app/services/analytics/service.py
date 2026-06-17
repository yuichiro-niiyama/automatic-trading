"""取引分析イベントの記録とチューニング集計。"""

from datetime import datetime
from typing import Any, Optional

from sqlalchemy.orm import Session

from app.models.trade_analytics_event import TradeAnalyticsEvent
from app.repositories.trade_analytics_repository import TradeAnalyticsRepository
from app.services.analytics.constants import (
    PeriodKey,
    UNMATCHED_ENTRY_EXPLANATION,
    resolve_period_since,
)
from app.services.analytics.event_recording import TradeAnalyticsEventRecorder
from app.services.analytics.lot_planning import TradeAnalyticsLotPlanner
from app.services.analytics.maintenance import TradeAnalyticsMaintenance
from app.services.analytics.trip_analysis import (
    close_direction as trip_close_direction,
    direction_summary_block,
    entry_direction as trip_entry_direction,
    match_round_trips as trip_match_round_trips,
)
from app.services.analytics.tuning_summary import build_tuning_summary as build_tuning_summary_impl
from app.services.analytics.tuning_summary import ledger_item
from app.services.analytics.tuning_summary import (
    strategy_recommendation as _strategy_recommendation,
    symbol_recommendation as _symbol_recommendation,
)

# 後方互換の re-export（scripts / tests が service から import する）
__all__ = [
    "PeriodKey",
    "TradeAnalyticsService",
    "UNMATCHED_ENTRY_EXPLANATION",
    "ledger_item",
    "resolve_period_since",
]

# テスト互換: _ledger_item エイリアス
_ledger_item = ledger_item


class TradeAnalyticsService:
    """戦略チューニング用データの記録・集計。記録失敗は取引処理を止めない。"""

    def __init__(self, db: Session) -> None:
        """Args:
            db: SQLAlchemy セッション。
        """
        self.db = db
        self.repo = TradeAnalyticsRepository(db)
        self._maintenance = TradeAnalyticsMaintenance(self)
        self._recorder = TradeAnalyticsEventRecorder(self)
        self._lot_planner = TradeAnalyticsLotPlanner(self)

    def record(self, *args: Any, **kwargs: Any) -> Optional[TradeAnalyticsEvent]:
        """分析イベントを1件記録する（TradeAnalyticsEventRecorder へ委譲）。"""
        return self._recorder.record(*args, **kwargs)

    @staticmethod
    def signal_idempotency_key(
        signal: str,
        symbol: str,
        strategy_name: str,
        minute_key: str,
    ) -> str:
        """シグナル冪等性キー（TradeAnalyticsEventRecorder へ委譲）。"""
        return TradeAnalyticsEventRecorder.signal_idempotency_key(
            signal, symbol, strategy_name, minute_key,
        )

    @staticmethod
    def order_idempotency_key(event_type: str, broker_order_id: str) -> str:
        """注文冪等性キー（TradeAnalyticsEventRecorder へ委譲）。"""
        return TradeAnalyticsEventRecorder.order_idempotency_key(event_type, broker_order_id)

    @staticmethod
    def exit_idempotency_key(event_type: str, position_id: str) -> str:
        """決済冪等性キー（TradeAnalyticsEventRecorder へ委譲）。"""
        return TradeAnalyticsEventRecorder.exit_idempotency_key(event_type, position_id)

    @staticmethod
    def session_close_idempotency_key(broker_order_id: str) -> str:
        """終場決済冪等性キー（TradeAnalyticsEventRecorder へ委譲）。"""
        return TradeAnalyticsEventRecorder.session_close_idempotency_key(broker_order_id)

    def record_broker_order(self, **kwargs: Any) -> None:
        """ブローカー注文イベント記録（TradeAnalyticsEventRecorder へ委譲）。"""
        self._recorder.record_broker_order(**kwargs)

    def record_session_close(self, **kwargs: Any) -> None:
        """終場決済イベント記録（TradeAnalyticsEventRecorder へ委譲）。"""
        self._recorder.record_session_close(**kwargs)

    def plan_closed_lots_for_symbol(self, **kwargs: Any) -> list[dict[str, Any]]:
        """閉じる建玉ロット計算（TradeAnalyticsLotPlanner へ委譲）。"""
        return self._lot_planner.plan_closed_lots_for_symbol(**kwargs)

    def get_open_lot_qty(self, symbol: str, direction: str, *, lookback_days: int = 7) -> float:
        """未決済ロット株数（TradeAnalyticsLotPlanner へ委譲）。"""
        return self._lot_planner.get_open_lot_qty(symbol, direction, lookback_days=lookback_days)

    def repair_exit_lot_links(self, *, since: Optional[datetime] = None) -> int:
        """closed_lots 未設定の決済イベント修復（Maintenance へ委譲）。"""
        return self._maintenance.repair_exit_lot_links(since=since)

    def repair_misclassified_cover_fills(self, *, since: Optional[datetime] = None) -> int:
        """買戻し誤記録の修復（Maintenance へ委譲）。"""
        return self._maintenance.repair_misclassified_cover_fills(since=since)

    def repair_session_close_orphans(self, *, since: Optional[datetime] = None) -> int:
        """終場決済の紐付け漏れ修復（Maintenance へ委譲）。"""
        return self._maintenance.repair_session_close_orphans(since=since)

    def collect_unmatched_entry_lots(self, **kwargs: Any) -> list[dict[str, Any]]:
        """未突合建玉列挙（TradeAnalyticsLotPlanner へ委譲）。"""
        return self._lot_planner.collect_unmatched_entry_lots(**kwargs)

    def prune_orphan_entry_logs(self, **kwargs: Any) -> dict[str, Any]:
        """幽霊建玉ログ削除（TradeAnalyticsLotPlanner へ委譲）。"""
        return self._lot_planner.prune_orphan_entry_logs(**kwargs)

    def repair_exit_strategy_attribution(self, *, since: Optional[datetime] = None) -> int:
        """戦略名欠落の決済イベント修復（Maintenance へ委譲）。"""
        return self._maintenance.repair_exit_strategy_attribution(since=since)

    @staticmethod
    def close_direction(ev: TradeAnalyticsEvent) -> Optional[str]:
        """決済方向判定（trip_analysis へ委譲）。"""
        return trip_close_direction(ev)

    @staticmethod
    def entry_direction(ent: TradeAnalyticsEvent) -> str:
        """建玉方向（trip_analysis へ委譲）。"""
        return trip_entry_direction(ent)

    @staticmethod
    def match_round_trips(
        entry_fills: list[TradeAnalyticsEvent],
        exit_events: list[TradeAnalyticsEvent],
        *,
        direction: str = "long",
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        """建玉ロットIDで決済と突合する（trip_analysis へ委譲）。"""
        return trip_match_round_trips(entry_fills, exit_events, direction=direction)

    @staticmethod
    def _filter_exits_for_direction(
        exit_events: list[TradeAnalyticsEvent],
        direction: str,
    ) -> list[TradeAnalyticsEvent]:
        """テスト互換: 指定方向の決済のみ返す。"""
        from app.services.analytics.trip_analysis import filter_exits_for_direction
        return filter_exits_for_direction(exit_events, direction)

    @staticmethod
    def _direction_summary_block(
        direction: str,
        entry_fills: list[TradeAnalyticsEvent],
        exit_events: list[TradeAnalyticsEvent],
    ) -> dict[str, Any]:
        """テスト互換: ロング/ショート片側の集計ブロック。"""
        return direction_summary_block(direction, entry_fills, exit_events)

    def repair_missing_entry_fills(self, *, since: Optional[datetime] = None) -> int:
        """ORDER_FILLED 未記録エントリーの補完（Maintenance へ委譲）。"""
        return self._maintenance.repair_missing_entry_fills(since=since)

    def get_events(
        self,
        *,
        event_type: Optional[str] = None,
        symbol: Optional[str] = None,
        strategy_name: Optional[str] = None,
        period: Optional[PeriodKey] = None,
        days: int = 7,
        limit: int = 200,
    ) -> list[TradeAnalyticsEvent]:
        """指定期間のイベント一覧を返す。

        Args:
            event_type: フィルタするイベント種別。None は全種別。
            symbol: 銘柄コードフィルタ。
            strategy_name: 戦略名フィルタ。
            period: 固定期間キー。
            days: period 未指定時の日数。
            limit: 取得上限。

        Returns:
            TradeAnalyticsEvent のリスト。
        """
        since, _, _ = resolve_period_since(period, days=days)
        return self.repo.list_events(
            event_type=event_type,
            symbol=symbol,
            strategy_name=strategy_name,
            since=since,
            limit=limit,
        )

    def lookup_entry_strategy(
        self,
        symbol: str,
        *,
        lookback_days: int = 7,
        before: Optional[datetime] = None,
    ) -> Optional[dict[str, Optional[str]]]:
        """エントリー戦略復元（TradeAnalyticsLotPlanner へ委譲）。"""
        return self._lot_planner.lookup_entry_strategy(
            symbol, lookback_days=lookback_days, before=before,
        )

    @staticmethod
    def resolve_exit_strategy_name(
        event: TradeAnalyticsEvent,
        *,
        fallback_lookup: Optional[dict[str, Optional[str]]] = None,
    ) -> Optional[str]:
        """決済イベントのエントリー戦略名解決（TradeAnalyticsLotPlanner へ委譲）。"""
        return TradeAnalyticsLotPlanner.resolve_exit_strategy_name(
            event, fallback_lookup=fallback_lookup,
        )

    def run_lot_link_maintenance(
        self,
        *,
        since: Optional[datetime] = None,
        include_legacy_repairs: bool = True,
    ) -> dict[str, int]:
        """分析DBのロット紐付け修復を一括実行する（Maintenance へ委譲）。"""
        return self._maintenance.run_lot_link_maintenance(
            since=since, include_legacy_repairs=include_legacy_repairs,
        )

    def build_tuning_summary(
        self,
        *,
        period: Optional[PeriodKey] = None,
        days: int = 30,
    ) -> dict[str, Any]:
        """銘柄・戦略別の集計と調整提案を返す（tuning_summary へ委譲）。"""
        return build_tuning_summary_impl(self, period=period, days=days)
