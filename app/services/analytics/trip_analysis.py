"""建玉ロットと決済イベントの突合・方向判定。"""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from app.core.trading_constants import ANALYTICS_PSEUDO_STRATEGIES
from app.models.trade_analytics_event import TradeAnalyticsEvent
from app.services.analytics.constants import (
    EXIT_KIND_LABELS,
    TRIP_EXIT_FIELD,
    UNMATCHED_ENTRY_EXPLANATION,
)
from app.services.analytics.position_lot_linking import match_round_trips_by_lots


def close_direction(ev: TradeAnalyticsEvent) -> Optional[str]:
    """決済がロング側かショート側か。SELL決済=ロング、BUY決済=ショート。"""
    side = (ev.side or "").upper()
    if ev.event_type == "ORDER_FILLED":
        if not (ev.details or {}).get("close_reason"):
            return None
        return "long" if side == "SELL" else "short"
    if side == "SELL":
        return "long"
    if side == "BUY":
        return "short"
    details = ev.details or {}
    pos_type = str(details.get("pos_type") or "").lower()
    if pos_type == "short":
        return "short"
    if pos_type == "long":
        return "long"
    if ev.event_type in (
        "STOP_LOSS_TRIGGERED",
        "TAKE_PROFIT_TRIGGERED",
        "SESSION_CLOSE_TRIGGERED",
        "STRATEGY_EXIT_TRIGGERED",
    ):
        return "long"
    return None


def entry_direction(ent: TradeAnalyticsEvent) -> str:
    """建玉方向。BUY=ロング、SELL=ショート。"""
    return "long" if (ent.side or "").upper() == "BUY" else "short"


def filter_exits_for_direction(
    exit_events: list[TradeAnalyticsEvent],
    direction: str,
) -> list[TradeAnalyticsEvent]:
    """指定方向の決済イベントのみ返す。"""
    return [ev for ev in exit_events if close_direction(ev) == direction]


def match_round_trips(
    entry_fills: list[TradeAnalyticsEvent],
    exit_events: list[TradeAnalyticsEvent],
    *,
    direction: str = "long",
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """建玉ロットID（broker_order_id）で決済と突合する。"""
    matched, unmatched = match_round_trips_by_lots(
        entry_fills, exit_events, direction=direction,
    )
    for row in matched:
        et = row.get("exit_event_type", "")
        row["exit_kind"] = EXIT_KIND_LABELS.get(et, et)
    return matched, unmatched


def direction_summary_block(
    direction: str,
    entry_fills: list[TradeAnalyticsEvent],
    exit_events: list[TradeAnalyticsEvent],
) -> dict[str, Any]:
    """ロング/ショート片側の集計ブロックを返す。"""
    filtered_exits = filter_exits_for_direction(exit_events, direction)
    matched, unmatched = match_round_trips(entry_fills, filtered_exits, direction=direction)
    for row in unmatched:
        row["explanation"] = UNMATCHED_ENTRY_EXPLANATION
    sl = sum(1 for e in filtered_exits if e.event_type == "STOP_LOSS_TRIGGERED")
    tp = sum(1 for e in filtered_exits if e.event_type == "TAKE_PROFIT_TRIGGERED")
    session = sum(1 for e in filtered_exits if e.event_type == "SESSION_CLOSE_TRIGGERED")
    risk = sl + tp
    label = "ロング" if direction == "long" else "ショート"
    return {
        "direction": direction,
        "label": label,
        "entries": len(entry_fills),
        "matched_round_trips": len(matched),
        "open_round_trips": len(unmatched),
        "stop_loss": sl,
        "take_profit": tp,
        "session_close": session,
        "total_exits": len(filtered_exits),
        "risk_exits": risk,
        "win_rate_pct": round(100.0 * tp / risk, 1) if risk else None,
        "matched_trips": matched,
        "unmatched_entries": unmatched,
    }


def aggregate_trip_exits(
    matched_trips: list[dict[str, Any]],
    unmatched_entries: list[dict[str, Any]],
) -> tuple[dict[str, dict[str, int]], dict[str, dict[str, int]]]:
    """突合結果から銘柄別・戦略別の決済内訳を作る。"""
    def _empty() -> dict[str, int]:
        return {
            "stop_loss": 0,
            "take_profit": 0,
            "session_close": 0,
            "strategy_exit": 0,
            "matched": 0,
            "open": 0,
        }

    by_symbol: dict[str, dict[str, int]] = defaultdict(_empty)
    by_strategy: dict[str, dict[str, int]] = defaultdict(_empty)
    for trip in matched_trips:
        sym = trip.get("symbol") or ""
        field = TRIP_EXIT_FIELD.get(trip.get("exit_event_type") or "", "strategy_exit")
        by_symbol[sym][field] += 1
        by_symbol[sym]["matched"] += 1
        strat = trip.get("entry_strategy")
        if strat and strat not in ANALYTICS_PSEUDO_STRATEGIES:
            by_strategy[strat][field] += 1
    for row in unmatched_entries:
        sym = row.get("symbol") or ""
        by_symbol[sym]["open"] += 1
    return dict(by_symbol), dict(by_strategy)


def ledger_sort_instant(ev: TradeAnalyticsEvent) -> datetime:
    """台帳表示用。約定は注文よりわずかに後として並べる。"""
    at = ev.created_at
    if at.tzinfo is None:
        at = at.replace(tzinfo=timezone.utc)
    if ev.event_type == "ORDER_FILLED":
        return at + timedelta(milliseconds=1)
    return at
