"""取引分析イベントの記録とチューニング集計。"""

import logging
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any

from sqlalchemy.orm import Session

from app.core.trading_constants import EXIT_STRATEGY_FALLBACK_LABEL
from app.models.trade_analytics_event import TradeAnalyticsEvent
from app.repositories.trade_analytics_repository import TradeAnalyticsRepository

logger = logging.getLogger(__name__)

EXIT_EVENT_TYPES = ("STOP_LOSS_TRIGGERED", "TAKE_PROFIT_TRIGGERED")
ORDER_EVENT_TYPES = ("ORDER_CREATED", "ORDER_FILLED", "ORDER_REJECTED")
SIGNAL_EVENT_TYPES = ("SIGNAL_BUY", "SIGNAL_SELL", "SIGNAL_FILTERED")


class TradeAnalyticsService:
    """戦略チューニング用データの記録・集計。記録失敗は取引処理を止めない。"""

    def __init__(self, db: Session) -> None:
        self.db = db
        self.repo = TradeAnalyticsRepository(db)

    def record(
        self,
        event_type: str,
        *,
        symbol: str | None = None,
        strategy_name: str | None = None,
        strategy_type: str | None = None,
        signal: str | None = None,
        side: str | None = None,
        qty: float | Decimal | None = None,
        price: float | Decimal | None = None,
        change_pct: float | Decimal | None = None,
        score: float | Decimal | None = None,
        trading_mode: str | None = None,
        broker_order_id: str | None = None,
        idempotency_key: str | None = None,
        message: str | None = None,
        details: dict[str, Any] | None = None,
    ) -> TradeAnalyticsEvent | None:
        """分析イベントを1件記録する。idempotency_key 重複時はスキップ。失敗時は None。"""
        try:
            if idempotency_key and self.repo.exists_by_idempotency_key(idempotency_key):
                return None
            entry = TradeAnalyticsEvent(
                event_type=event_type,
                symbol=symbol,
                strategy_name=strategy_name,
                strategy_type=strategy_type,
                signal=signal,
                side=side,
                qty=Decimal(str(qty)) if qty is not None else None,
                price=Decimal(str(price)) if price is not None else None,
                change_pct=Decimal(str(change_pct)) if change_pct is not None else None,
                score=Decimal(str(score)) if score is not None else None,
                trading_mode=trading_mode,
                broker_order_id=broker_order_id,
                idempotency_key=idempotency_key,
                message=message,
                details=details,
            )
            self.repo.create(entry)
            return entry
        except Exception:
            logger.exception("Failed to record trade analytics event: %s %s", event_type, symbol)
            return None

    @staticmethod
    def signal_idempotency_key(
        signal: str,
        symbol: str,
        strategy_name: str,
        minute_key: str,
    ) -> str:
        """同一分・同一銘柄・同一戦略のシグナル重複を防ぐキー。"""
        return f"SIGNAL:{signal}:{symbol}:{strategy_name}:{minute_key}"

    @staticmethod
    def order_idempotency_key(event_type: str, broker_order_id: str) -> str:
        """注文イベントの重複を防ぐキー。"""
        return f"{event_type}:{broker_order_id}"

    @staticmethod
    def exit_idempotency_key(event_type: str, position_id: str) -> str:
        """損切・利確の重複記録を防ぐキー。"""
        return f"{event_type}:{position_id}"

    def get_events(
        self,
        *,
        event_type: str | None = None,
        symbol: str | None = None,
        strategy_name: str | None = None,
        days: int = 7,
        limit: int = 200,
    ) -> list[TradeAnalyticsEvent]:
        """指定期間のイベント一覧を返す。"""
        since = datetime.now(timezone.utc) - timedelta(days=max(days, 1))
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
    ) -> dict[str, str | None] | None:
        """損切・利確時にエントリー戦略を復元する（再起動後フォールバック）。"""
        since = datetime.now(timezone.utc) - timedelta(days=max(lookback_days, 1))
        name, stype = self.repo.latest_entry_strategy_for_symbol(symbol, since=since)
        if not name:
            return None
        return {"strategy_name": name, "strategy_type": stype}

    def build_tuning_summary(self, days: int = 30) -> dict[str, Any]:
        """銘柄・戦略別の集計と調整提案を返す。"""
        since = datetime.now(timezone.utc) - timedelta(days=max(days, 1))
        track_types = list(EXIT_EVENT_TYPES + ORDER_EVENT_TYPES + SIGNAL_EVENT_TYPES)

        by_symbol: dict[str, dict[str, int]] = {}
        for sym, etype, cnt in self.repo.count_by_symbol_and_type(track_types, since=since):
            key = sym or "（銘柄不明）"
            by_symbol.setdefault(key, {})[etype] = cnt

        by_strategy: dict[str, dict[str, int]] = {}
        for strat, etype, cnt in self.repo.count_by_strategy_and_type(track_types, since=since):
            key = strat or EXIT_STRATEGY_FALLBACK_LABEL
            by_strategy.setdefault(key, {})[etype] = cnt

        symbol_scores = []
        for symbol, counts in sorted(by_symbol.items()):
            sl = counts.get("STOP_LOSS_TRIGGERED", 0)
            tp = counts.get("TAKE_PROFIT_TRIGGERED", 0)
            exits = sl + tp
            tp_rate = round(100.0 * tp / exits, 1) if exits else None
            symbol_scores.append({
                "symbol": symbol,
                "stop_loss": sl,
                "take_profit": tp,
                "tp_rate_pct": tp_rate,
                "signals": counts.get("SIGNAL_BUY", 0) + counts.get("SIGNAL_SELL", 0),
                "orders": counts.get("ORDER_CREATED", 0),
                "recommendation": _symbol_recommendation(sl, tp, tp_rate),
            })

        strategy_scores = []
        for strategy, counts in sorted(by_strategy.items()):
            sl = counts.get("STOP_LOSS_TRIGGERED", 0)
            tp = counts.get("TAKE_PROFIT_TRIGGERED", 0)
            exits = sl + tp
            tp_rate = round(100.0 * tp / exits, 1) if exits else None
            strategy_scores.append({
                "strategy_name": strategy,
                "stop_loss": sl,
                "take_profit": tp,
                "tp_rate_pct": tp_rate,
                "signals": counts.get("SIGNAL_BUY", 0) + counts.get("SIGNAL_SELL", 0),
                "orders": counts.get("ORDER_CREATED", 0),
                "recommendation": _strategy_recommendation(sl, tp, tp_rate),
            })

        return {
            "days": days,
            "since": since.isoformat(),
            "total_events": sum(sum(c.values()) for c in by_symbol.values()),
            "by_symbol": sorted(
                symbol_scores,
                key=lambda x: (x["tp_rate_pct"] is not None, x.get("tp_rate_pct") or 0),
            ),
            "by_strategy": sorted(
                strategy_scores,
                key=lambda x: (x["tp_rate_pct"] is not None, x.get("tp_rate_pct") or 0),
            ),
            "notes": [
                "Bot 運用中は取引分析イベントが自動記録されます（重複は idempotency_key で除外）。",
                "集計は GET /api/analytics/tuning-summary、管理 UI /analytics、または task analytics:tuning で確認できます。",
                "データが少ない場合は判断を保留し、ペーパー運用を継続してください。",
            ],
        }


def _symbol_recommendation(sl: int, tp: int, tp_rate: float | None) -> str:
    """銘柄向けの簡易提案文を返す。"""
    exits = sl + tp
    if exits < 3:
        return "keep_watch"
    if tp_rate is not None and tp_rate < 35:
        return "consider_remove"
    if tp_rate is not None and tp_rate >= 55:
        return "keep_priority"
    return "keep"


def _strategy_recommendation(sl: int, tp: int, tp_rate: float | None) -> str:
    """戦略向けの簡易提案文を返す。"""
    exits = sl + tp
    if exits < 3:
        return "keep_watch"
    if tp_rate is not None and tp_rate < 35:
        return "tighten_filters"
    if tp_rate is not None and tp_rate >= 55:
        return "keep_priority"
    return "keep"
