"""取引分析イベントの記録とチューニング集計。"""

import logging
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any, Literal

from sqlalchemy.orm import Session

from app.core.trading_constants import (
    ANALYTICS_PSEUDO_STRATEGIES,
    EXIT_STRATEGY_FALLBACK_LABEL,
    USMarketSession,
)
from app.models.trade_analytics_event import TradeAnalyticsEvent
from app.repositories.trade_analytics_repository import TradeAnalyticsRepository

logger = logging.getLogger(__name__)

EXIT_EVENT_TYPES = (
    "STOP_LOSS_TRIGGERED",
    "TAKE_PROFIT_TRIGGERED",
    "SESSION_CLOSE_TRIGGERED",
)
ORDER_EVENT_TYPES = ("ORDER_CREATED", "ORDER_FILLED", "ORDER_REJECTED")
SIGNAL_EVENT_TYPES = ("SIGNAL_BUY", "SIGNAL_SELL", "SIGNAL_FILTERED")

PeriodKey = Literal["today", "7d", "30d"]

PERIOD_LABELS: dict[PeriodKey, str] = {
    "today": "今日（米国取引日）",
    "7d": "過去7日",
    "30d": "過去30日",
}


def resolve_period_since(period: PeriodKey | None = None, *, days: int | None = None) -> tuple[datetime, PeriodKey, str]:
    """集計期間の開始時刻・キー・表示ラベルを返す。"""
    if period == "today":
        return USMarketSession.market_day_start(), "today", PERIOD_LABELS["today"]
    if period == "7d":
        return datetime.now(timezone.utc) - timedelta(days=7), "7d", PERIOD_LABELS["7d"]
    if period == "30d":
        return datetime.now(timezone.utc) - timedelta(days=30), "30d", PERIOD_LABELS["30d"]
    d = max(days or 30, 1)
    key: PeriodKey = "7d" if d <= 7 else "30d"
    return datetime.now(timezone.utc) - timedelta(days=d), key, f"過去{d}日"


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
        created_at: datetime | None = None,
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
            if created_at is not None:
                entry.created_at = created_at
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

    @staticmethod
    def session_close_idempotency_key(broker_order_id: str) -> str:
        """終場決済の重複記録を防ぐキー。"""
        return f"SESSION_CLOSE_TRIGGERED:{broker_order_id}"

    def record_broker_order(
        self,
        *,
        symbol: str,
        side: str,
        qty: float | Decimal,
        broker_order_id: str,
        status: str,
        trading_mode: str | None,
        strategy_name: str | None = None,
        strategy_type: str | None = None,
        price: float | Decimal | None = None,
        close_reason: str | None = None,
        created_at: datetime | None = None,
    ) -> None:
        """ブローカー直発注（リスク決済・終場決済等）の注文イベントを記録する。"""
        details: dict[str, Any] = {
            "broker_order_id": broker_order_id,
            "status": status,
        }
        if close_reason:
            details["close_reason"] = close_reason
        self.record(
            "ORDER_CREATED",
            symbol=symbol,
            strategy_name=strategy_name,
            strategy_type=strategy_type,
            side=side,
            qty=qty,
            price=price,
            trading_mode=trading_mode,
            broker_order_id=broker_order_id,
            idempotency_key=self.order_idempotency_key("ORDER_CREATED", broker_order_id),
            details=details,
            created_at=created_at,
        )
        if status in ("FILLED", "PARTIAL"):
            self.record(
                "ORDER_FILLED",
                symbol=symbol,
                strategy_name=strategy_name,
                strategy_type=strategy_type,
                side=side,
                qty=qty,
                price=price,
                trading_mode=trading_mode,
                broker_order_id=broker_order_id,
                idempotency_key=self.order_idempotency_key("ORDER_FILLED", broker_order_id),
                details=details,
                created_at=created_at,
            )

    def record_session_close(
        self,
        *,
        symbol: str,
        side: str,
        qty: float | Decimal,
        broker_order_id: str,
        status: str,
        trading_mode: str | None,
        reason: str,
        strategy_name: str | None = None,
        strategy_type: str | None = None,
        price: float | Decimal | None = None,
        created_at: datetime | None = None,
    ) -> None:
        """終場前の自動決済を分析イベントとして記録する（エントリー戦略に帰属）。"""
        details: dict[str, Any] = {
            "reason": reason,
            "broker_order_id": broker_order_id,
            "exit_channel": "session_close",
        }
        if strategy_name:
            details["entry_strategy_name"] = strategy_name
        self.record(
            "SESSION_CLOSE_TRIGGERED",
            symbol=symbol,
            strategy_name=strategy_name,
            strategy_type=strategy_type,
            side=side,
            qty=qty,
            price=price,
            trading_mode=trading_mode,
            broker_order_id=broker_order_id,
            message=reason,
            idempotency_key=self.session_close_idempotency_key(broker_order_id),
            details=details,
            created_at=created_at,
        )
        self.record_broker_order(
            symbol=symbol,
            side=side,
            qty=qty,
            broker_order_id=broker_order_id,
            status=status,
            trading_mode=trading_mode,
            strategy_name=strategy_name,
            strategy_type=strategy_type,
            price=price,
            close_reason=reason,
            created_at=created_at,
        )

    def repair_missing_entry_fills(self, *, since: datetime | None = None) -> int:
        """ORDER_CREATED 済み・ORDER_FILLED 未記録のエントリー注文に約定イベントを補完する。"""
        created_rows = self.repo.list_events(
            event_type="ORDER_CREATED",
            since=since,
            limit=500,
        )
        repaired = 0
        for row in created_rows:
            if row.details and row.details.get("close_reason"):
                continue
            if not row.broker_order_id:
                continue
            fill_key = self.order_idempotency_key("ORDER_FILLED", row.broker_order_id)
            if self.repo.exists_by_idempotency_key(fill_key):
                continue
            self.record(
                "ORDER_FILLED",
                symbol=row.symbol,
                strategy_name=row.strategy_name,
                strategy_type=row.strategy_type,
                side=row.side,
                qty=row.qty,
                price=row.price,
                trading_mode=row.trading_mode,
                broker_order_id=row.broker_order_id,
                idempotency_key=fill_key,
                details=row.details,
                created_at=row.created_at,
            )
            repaired += 1
        return repaired

    def get_events(
        self,
        *,
        event_type: str | None = None,
        symbol: str | None = None,
        strategy_name: str | None = None,
        period: PeriodKey | None = None,
        days: int = 7,
        limit: int = 200,
    ) -> list[TradeAnalyticsEvent]:
        """指定期間のイベント一覧を返す。"""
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
        before: datetime | None = None,
    ) -> dict[str, str | None] | None:
        """損切・利確時にエントリー戦略を復元する（再起動後フォールバック）。"""
        since = datetime.now(timezone.utc) - timedelta(days=max(lookback_days, 1))
        if before is not None:
            since = min(since, before - timedelta(days=lookback_days))
        name, stype = self.repo.latest_entry_strategy_for_symbol(symbol, since=since)
        if not name:
            return None
        return {"strategy_name": name, "strategy_type": stype}

    def build_tuning_summary(
        self,
        *,
        period: PeriodKey | None = None,
        days: int = 30,
    ) -> dict[str, Any]:
        """銘柄・戦略別の集計と調整提案を返す。"""
        since, period_key, period_label = resolve_period_since(period, days=days)
        track_types = list(EXIT_EVENT_TYPES + ORDER_EVENT_TYPES + SIGNAL_EVENT_TYPES)

        by_symbol: dict[str, dict[str, int]] = {}
        for sym, etype, cnt in self.repo.count_by_symbol_and_type(track_types, since=since):
            key = sym or "（銘柄不明）"
            by_symbol.setdefault(key, {})[etype] = cnt

        entry_by_symbol = dict(self.repo.count_entry_orders(since=since, group_by="symbol"))
        entry_by_strategy = dict(self.repo.count_entry_orders(since=since, group_by="strategy"))
        fill_by_symbol = dict(self.repo.count_entry_fills(since=since, group_by="symbol"))
        fill_by_strategy = dict(self.repo.count_entry_fills(since=since, group_by="strategy"))

        by_strategy: dict[str, dict[str, int]] = {}
        for strat, etype, cnt in self.repo.count_by_strategy_and_type(track_types, since=since):
            key = strat or EXIT_STRATEGY_FALLBACK_LABEL
            if key in ANALYTICS_PSEUDO_STRATEGIES:
                continue
            if etype == "SESSION_CLOSE_TRIGGERED":
                continue
            by_strategy.setdefault(key, {})[etype] = cnt

        def _score_row(
            key: str,
            counts: dict[str, int],
            *,
            kind: str,
            entries: int,
            entries_filled: int,
        ) -> dict[str, Any]:
            sl = counts.get("STOP_LOSS_TRIGGERED", 0)
            tp = counts.get("TAKE_PROFIT_TRIGGERED", 0)
            session_close = counts.get("SESSION_CLOSE_TRIGGERED", 0)
            risk_exits = sl + tp
            total_exits = risk_exits + session_close
            tp_rate = round(100.0 * tp / risk_exits, 1) if risk_exits else None
            row: dict[str, Any] = {
                "stop_loss": sl,
                "take_profit": tp,
                "session_close": session_close,
                "total_exits": total_exits,
                "tp_rate_pct": tp_rate,
                "signals": counts.get("SIGNAL_BUY", 0) + counts.get("SIGNAL_SELL", 0),
                "entries": entries,
                "entries_filled": entries_filled,
                "orders": entries,
                "orders_filled": entries_filled,
            }
            if kind == "symbol":
                row["symbol"] = key
                row["recommendation"] = _symbol_recommendation(sl, tp, tp_rate)
            else:
                row["strategy_name"] = key
                row["recommendation"] = _strategy_recommendation(sl, tp, tp_rate)
            return row

        symbol_scores = [
            _score_row(
                symbol, counts, kind="symbol",
                entries=entry_by_symbol.get(symbol, 0),
                entries_filled=fill_by_symbol.get(symbol, 0),
            )
            for symbol, counts in sorted(by_symbol.items())
        ]
        strategy_scores = [
            _score_row(
                strategy, counts, kind="strategy",
                entries=entry_by_strategy.get(strategy, 0),
                entries_filled=fill_by_strategy.get(strategy, 0),
            )
            for strategy, counts in sorted(by_strategy.items())
        ]

        active_symbols = [
            r for r in symbol_scores
            if r["entries"] > 0 or r["total_exits"] > 0
        ]
        active_strategies = [
            r for r in strategy_scores
            if r["entries"] > 0 or r["stop_loss"] > 0 or r["take_profit"] > 0
        ]

        session_close_rows = [
            {
                "symbol": ev.symbol,
                "side": ev.side,
                "qty": float(ev.qty) if ev.qty is not None else None,
                "entry_strategy": (
                    (ev.details or {}).get("entry_strategy_name")
                    or ev.strategy_name
                ),
                "created_at": ev.created_at.isoformat(),
                "message": ev.message,
            }
            for ev in self.repo.list_session_closes(since=since, limit=50)
        ]

        ledger = [
            _ledger_item(ev)
            for ev in reversed(self.repo.list_trade_ledger_events(since=since, limit=80))
        ]

        totals = {
            "entries": sum(r["entries"] for r in symbol_scores),
            "entries_filled": sum(r["entries_filled"] for r in symbol_scores),
            "stop_loss": sum(r["stop_loss"] for r in symbol_scores),
            "take_profit": sum(r["take_profit"] for r in symbol_scores),
            "session_close": sum(r["session_close"] for r in symbol_scores),
            "total_exits": sum(r["total_exits"] for r in symbol_scores),
            "orders": sum(r["entries"] for r in symbol_scores),
            "orders_filled": sum(r["entries_filled"] for r in symbol_scores),
        }

        return {
            "period": period_key,
            "period_label": period_label,
            "days": days if period is None else None,
            "since": since.isoformat(),
            "total_events": sum(sum(c.values()) for c in by_symbol.values()),
            "totals": totals,
            "ledger": ledger,
            "session_closes": session_close_rows,
            "by_symbol": sorted(
                active_symbols,
                key=lambda x: (x["entries"] + x["total_exits"], x.get("symbol", "")),
                reverse=True,
            ),
            "by_strategy": sorted(
                active_strategies,
                key=lambda x: (x["entries"], x.get("strategy_name", "")),
                reverse=True,
            ),
            "notes": [
                f"表示期間: {period_label}（米国株は ET 4:00 区切りの取引日）。",
                "エントリー = 新規建玉の注文。決済 = 損切 + 利確 + 終場前自動決済。",
                "注文7件・決済3件なら、残り4件はエントリーです（上の取引台帳で確認できます）。",
                "終場決済は戦略の失敗ではなく、引け前に残ポジションを閉じる運用ルールです。",
            ],
        }


def _ledger_item(ev: TradeAnalyticsEvent) -> dict[str, Any]:
    """取引台帳1行分の表示用 dict。"""
    labels = {
        "ORDER_CREATED": "注文",
        "ORDER_FILLED": "約定",
        "STOP_LOSS_TRIGGERED": "損切",
        "TAKE_PROFIT_TRIGGERED": "利確",
        "SESSION_CLOSE_TRIGGERED": "終場決済",
    }
    return {
        "at": ev.created_at.isoformat(),
        "kind": labels.get(ev.event_type, ev.event_type),
        "event_type": ev.event_type,
        "symbol": ev.symbol,
        "side": ev.side,
        "qty": float(ev.qty) if ev.qty is not None else None,
        "strategy_name": ev.strategy_name,
        "message": ev.message,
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
