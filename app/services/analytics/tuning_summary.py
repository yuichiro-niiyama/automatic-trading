"""銘柄・戦略別チューニング集計と台帳表示。"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Optional

from app.core.trading_constants import (
    ANALYTICS_PSEUDO_STRATEGIES,
    EXIT_STRATEGY_FALLBACK_LABEL,
)
from app.models.trade_analytics_event import TradeAnalyticsEvent
from app.services.analytics.constants import (
    EXIT_EVENT_TYPES,
    ORDER_EVENT_TYPES,
    PeriodKey,
    SIGNAL_EVENT_TYPES,
    resolve_period_since,
)
from app.services.analytics.trip_analysis import (
    aggregate_trip_exits,
    direction_summary_block,
    ledger_sort_instant,
)

if TYPE_CHECKING:
    from app.services.analytics.service import TradeAnalyticsService


def build_tuning_summary(
    service: TradeAnalyticsService,
    *,
    period: Optional[PeriodKey] = None,
    days: int = 30,
) -> dict[str, Any]:
    """銘柄・戦略別の集計と調整提案を返す（読み取り専用）。

    Args:
        service: TradeAnalyticsService インスタンス。
        period: 固定期間キー。None のとき days を使用。
        days: period 未指定時の日数。

    Returns:
        期間ラベル・totals・by_symbol・by_strategy・ledger 等を含む dict。
    """
    since, period_key, period_label = resolve_period_since(period, days=days)
    long_entries = service.repo.list_long_entry_fills_chronological(since=since, limit=500)
    short_entries = service.repo.list_short_entry_fills_chronological(since=since, limit=500)
    # STRATEGY_EXIT_TRIGGERED を含む。ORDER_FILLED の SELL/BUY はショート建玉と混同するため使わない。
    exit_events = service.repo.list_exit_events_chronological(since=since, limit=500)

    long_block = direction_summary_block("long", long_entries, exit_events)
    short_block = direction_summary_block("short", short_entries, exit_events)
    matched_trips = long_block["matched_trips"] + short_block["matched_trips"]
    unmatched_entries = long_block["unmatched_entries"] + short_block["unmatched_entries"]
    sym_trip_exits, strat_trip_exits = aggregate_trip_exits(matched_trips, unmatched_entries)

    # イベント種別ごとの銘柄・戦略カウント
    track_types = list(EXIT_EVENT_TYPES + ORDER_EVENT_TYPES + SIGNAL_EVENT_TYPES)

    by_symbol: dict[str, dict[str, int]] = {}
    for sym, etype, cnt in service.repo.count_by_symbol_and_type(track_types, since=since):
        key = sym or "（銘柄不明）"
        by_symbol.setdefault(key, {})[etype] = cnt

    entry_by_symbol = dict(service.repo.count_entry_orders(since=since, group_by="symbol"))
    entry_by_strategy = dict(service.repo.count_entry_orders(since=since, group_by="strategy"))
    fill_by_symbol = dict(service.repo.count_entry_fills(since=since, group_by="symbol"))
    short_fill_by_symbol = dict(service.repo.count_short_entry_fills(since=since, group_by="symbol"))
    fill_by_strategy = dict(service.repo.count_entry_fills(since=since, group_by="strategy"))
    short_fill_by_strategy = dict(service.repo.count_short_entry_fills(since=since, group_by="strategy"))

    by_strategy: dict[str, dict[str, int]] = {}
    for strat, etype, cnt in service.repo.count_by_strategy_and_type(track_types, since=since):
        key = strat or EXIT_STRATEGY_FALLBACK_LABEL
        if key in ANALYTICS_PSEUDO_STRATEGIES:
            continue
        if etype == "SESSION_CLOSE_TRIGGERED":
            continue
        by_strategy.setdefault(key, {})[etype] = cnt

    # 戦略名欠落の決済をエントリー戦略へ再帰属（集計の信頼性）
    for ev in service.repo.list_events(event_type=None, since=since, limit=500):
        if ev.event_type not in (
            "STOP_LOSS_TRIGGERED", "TAKE_PROFIT_TRIGGERED", "STRATEGY_EXIT_TRIGGERED",
        ):
            continue
        if ev.strategy_name:
            continue
        looked = (
            service.lookup_entry_strategy(ev.symbol or "", before=ev.created_at)
            if ev.symbol
            else None
        )
        strat = service.resolve_exit_strategy_name(ev, fallback_lookup=looked)
        if not strat or strat in ANALYTICS_PSEUDO_STRATEGIES:
            continue
        bucket = by_strategy.setdefault(strat, {})
        bucket[ev.event_type] = bucket.get(ev.event_type, 0) + 1
        fallback = EXIT_STRATEGY_FALLBACK_LABEL
        if fallback in by_strategy and by_strategy[fallback].get(ev.event_type, 0) > 0:
            by_strategy[fallback][ev.event_type] -= 1

    def _score_row(
        key: str,
        counts: dict[str, int],
        *,
        kind: str,
        entries: int,
        entries_filled: int,
        trip_exits: Optional[dict[str, int]] = None,
    ) -> dict[str, Any]:
        """銘柄または戦略1行分のスコア dict を組み立てる。

        Args:
            key: 銘柄コードまたは戦略名。
            counts: イベント種別ごとの件数。
            kind: "symbol" または "strategy"。
            entries: エントリー注文数（ロング）。
            entries_filled: エントリー約定数（ロング）。
            trip_exits: 往復突合ベースの決済内訳。None のとき counts を使用。

        Returns:
            表示・推奨文付きのスコア行 dict。
        """
        te = trip_exits or {}
        sl = te.get("stop_loss", counts.get("STOP_LOSS_TRIGGERED", 0))
        tp = te.get("take_profit", counts.get("TAKE_PROFIT_TRIGGERED", 0))
        session_close = te.get("session_close", counts.get("SESSION_CLOSE_TRIGGERED", 0))
        strategy_exit = te.get("strategy_exit", 0)
        risk_exits = sl + tp
        total_exits = sl + tp + session_close + strategy_exit
        tp_rate = round(100.0 * tp / risk_exits, 1) if risk_exits else None
        long_ent = entries
        if kind == "symbol":
            short_ent = short_fill_by_symbol.get(key, 0)
        else:
            short_ent = short_fill_by_strategy.get(key, 0)
        row: dict[str, Any] = {
            "stop_loss": sl,
            "take_profit": tp,
            "session_close": session_close,
            "strategy_exit": strategy_exit,
            "total_exits": total_exits,
            "matched_round_trips": te.get("matched", 0),
            "open_round_trips": te.get("open", 0),
            "tp_rate_pct": tp_rate,
            "signals": counts.get("SIGNAL_BUY", 0) + counts.get("SIGNAL_SELL", 0),
            "entries": long_ent + short_ent,
            "entries_filled": entries_filled + short_ent,
            "long_entries": long_ent,
            "short_entries": short_ent,
            "orders": long_ent + short_ent,
            "orders_filled": entries_filled + short_ent,
        }
        if kind == "symbol":
            row["symbol"] = key
            row["recommendation"] = symbol_recommendation(sl, tp, tp_rate)
        else:
            row["strategy_name"] = key
            row["recommendation"] = strategy_recommendation(sl, tp, tp_rate)
        return row

    symbol_keys = set(by_symbol.keys()) | set(sym_trip_exits.keys())
    # 銘柄ごとのスコア行を組み立て（往復突合ベースの決済内訳を反映）
    symbol_scores = [
        _score_row(
            symbol, by_symbol.get(symbol, {}), kind="symbol",
            entries=entry_by_symbol.get(symbol, 0),
            entries_filled=fill_by_symbol.get(symbol, 0),
            trip_exits=sym_trip_exits.get(symbol),
        )
        for symbol in sorted(symbol_keys)
    ]
    strategy_keys = (
        set(by_strategy.keys())
        | set(entry_by_strategy.keys())
        | set(strat_trip_exits.keys())
    )
    strategy_scores = [
        _score_row(
            strategy, by_strategy.get(strategy, {}), kind="strategy",
            entries=entry_by_strategy.get(strategy, 0),
            entries_filled=fill_by_strategy.get(strategy, 0),
            trip_exits=strat_trip_exits.get(strategy),
        )
        for strategy in sorted(strategy_keys)
    ]

    active_symbols = [
        r for r in symbol_scores
        if r["entries"] > 0 or r["total_exits"] > 0
    ]
    # エントリーまたは決済があった戦略のみ表示対象
    active_strategies = [
        r for r in strategy_scores
        if r["entries"] > 0 or r["total_exits"] > 0
    ]

    # 終場決済とエントリーの突合（表示用戦略名）
    session_entry_strategy: dict[str, str] = {}
    for trip in matched_trips:
        if trip.get("exit_event_type") == "SESSION_CLOSE_TRIGGERED" and trip.get("entry_strategy"):
            session_entry_strategy[f"{trip['symbol']}:{trip['exit_at']}"] = trip["entry_strategy"]

    session_close_rows = []
    for ev in service.repo.list_session_closes(since=since, limit=50):
        looked = (
            service.lookup_entry_strategy(ev.symbol or "", before=ev.created_at)
            if ev.symbol and not ev.strategy_name
            else None
        )
        trip_key = f"{ev.symbol}:{ev.created_at.isoformat()}"
        entry_strat = (
            session_entry_strategy.get(trip_key)
            or (ev.details or {}).get("entry_strategy_name")
            or ev.strategy_name
            or (looked or {}).get("strategy_name")
        )
        reason = ev.message or "auto_session_close"
        if reason == "auto_session_close":
            reason = "取引セッション終了前の自動決済（Bot設定）"
        session_close_rows.append({
            "symbol": ev.symbol,
            "side": ev.side,
            "qty": float(ev.qty) if ev.qty is not None else None,
            "entry_strategy": entry_strat or "（記録漏れ・台帳から復元できず）",
            "created_at": ev.created_at.isoformat(),
            "message": reason,
        })

    ledger_events = service.repo.list_trade_ledger_events(since=since, limit=80)
    ledger_events.sort(key=ledger_sort_instant, reverse=True)
    # 直近の取引台帳行を表示用 dict に変換
    ledger = [ledger_item(ev) for ev in ledger_events]

    total_long_entries = long_block["entries"]
    total_short_entries = short_block["entries"]
    stop_loss = long_block["stop_loss"] + short_block["stop_loss"]
    take_profit = long_block["take_profit"] + short_block["take_profit"]
    session_close = long_block["session_close"] + short_block["session_close"]
    risk_exits = stop_loss + take_profit
    win_rate_pct = round(100.0 * take_profit / risk_exits, 1) if risk_exits else None

    totals = {
        "entries": total_long_entries + total_short_entries,
        "entries_filled": total_long_entries + total_short_entries,
        "long_entries": total_long_entries,
        "short_entries": total_short_entries,
        "stop_loss": stop_loss,
        "take_profit": take_profit,
        "session_close": session_close,
        "total_exits": long_block["total_exits"] + short_block["total_exits"],
        "risk_exits": risk_exits,
        "win_rate_pct": win_rate_pct,
        "matched_round_trips": len(matched_trips),
        "open_round_trips": len(unmatched_entries),
        "orders": total_long_entries + total_short_entries,
        "orders_filled": total_long_entries + total_short_entries,
    }
    by_direction = [
        {k: v for k, v in long_block.items() if k not in ("matched_trips", "unmatched_entries")},
        {k: v for k, v in short_block.items() if k not in ("matched_trips", "unmatched_entries")},
    ]

    return {
        "period": period_key,
        "period_label": period_label,
        "days": days if period is None else None,
        "since": since.isoformat(),
        "total_events": sum(sum(c.values()) for c in by_symbol.values()),
        "totals": totals,
        "by_direction": by_direction,
        "ledger": ledger,
        "matched_round_trips": matched_trips,
        "unmatched_entries": unmatched_entries,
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
            "ロング建玉=BUY / ショート建玉=SELL。決済はロング=SELL・ショート=BUY（損切/利確/終場/戦略）。",
            "利確率 = 利確÷（損切+利確）。終場決済は勝率に含めません。",
        ],
    }


def ledger_position_and_action(ev: TradeAnalyticsEvent) -> tuple[str, str]:
    """台帳用のポジション方向と建玉/決済ラベル。

    Args:
        ev: 台帳行の元イベント。

    Returns:
        (position_side, action) のタプル。例: ("ロング", "建")。
    """
    side = (ev.side or "").upper()
    et = ev.event_type
    close_reason = (ev.details or {}).get("close_reason")

    # 決済トリガーイベントは side からロング/ショートを判定
    if et == "STOP_LOSS_TRIGGERED":
        return ("ロング", "損切") if side == "SELL" else ("ショート", "損切")
    if et == "TAKE_PROFIT_TRIGGERED":
        return ("ロング", "利確") if side == "SELL" else ("ショート", "利確")
    if et == "SESSION_CLOSE_TRIGGERED":
        return ("ロング", "終場") if side == "SELL" else ("ショート", "終場")
    if et == "STRATEGY_EXIT_TRIGGERED":
        return ("ロング", "戦略決") if side == "SELL" else ("ショート", "戦略決")
    if et in ("ORDER_CREATED", "ORDER_FILLED"):
        if close_reason:
            pos = "ロング" if side == "SELL" else "ショート"
            reason_l = str(close_reason).lower()
            # close_reason から終場・損切・利確を判定
            if (
                "session" in reason_l
                or "終場" in str(close_reason)
                or "終了前" in str(close_reason)
                or "セッション終了" in str(close_reason)
                or reason_l in {"auto_session_close", "session_close"}
            ):
                return (pos, "終場")
            if "stop" in reason_l or reason_l == "stop_loss":
                return (pos, "損切")
            if "profit" in reason_l or reason_l == "take_profit":
                return (pos, "利確")
            return (pos, "リスク決")
        if side == "BUY":
            return ("ロング", "建")
        if side == "SELL":
            return ("ショート", "建")
    return ("—", "—")


def ledger_item(ev: TradeAnalyticsEvent) -> dict[str, Any]:
    """取引台帳1行分の表示用 dict。

    Args:
        ev: 台帳行の元イベント。

    Returns:
        at / kind / symbol / action 等を含む表示用 dict。
    """
    kind_labels = {
        "ORDER_CREATED": "注文",
        "ORDER_FILLED": "約定",
        "STOP_LOSS_TRIGGERED": "損切",
        "TAKE_PROFIT_TRIGGERED": "利確",
        "SESSION_CLOSE_TRIGGERED": "終場",
        "STRATEGY_EXIT_TRIGGERED": "戦略決",
    }
    position_side, action = ledger_position_and_action(ev)
    return {
        "at": ev.created_at.isoformat(),
        "kind": kind_labels.get(ev.event_type, ev.event_type),
        "event_type": ev.event_type,
        "symbol": ev.symbol,
        "side": ev.side,
        "position_side": position_side,
        "action": action,
        "qty": float(ev.qty) if ev.qty is not None else None,
        "strategy_name": ev.strategy_name,
        "message": ev.message,
    }


def symbol_recommendation(sl: int, tp: int, tp_rate: Optional[float]) -> str:
    """銘柄向けの簡易提案文を返す。

    Args:
        sl: 損切件数。
        tp: 利確件数。
        tp_rate: 利確率（%）。None のとき件数のみで判定。

    Returns:
        keep_watch / consider_remove / keep_priority / keep のいずれか。
    """
    exits = sl + tp
    # サンプル不足は様子見、低利確率は除外候補
    if exits < 3:
        return "keep_watch"
    if tp_rate is not None and tp_rate < 35:
        return "consider_remove"
    if tp_rate is not None and tp_rate >= 55:
        return "keep_priority"
    return "keep"


def strategy_recommendation(sl: int, tp: int, tp_rate: Optional[float]) -> str:
    """戦略向けの簡易提案文を返す。

    Args:
        sl: 損切件数。
        tp: 利確件数。
        tp_rate: 利確率（%）。None のとき件数のみで判定。

    Returns:
        keep_watch / tighten_filters / keep_priority / keep のいずれか。
    """
    exits = sl + tp
    # サンプル不足は様子見、低利確率はフィルタ強化を推奨
    if exits < 3:
        return "keep_watch"
    if tp_rate is not None and tp_rate < 35:
        return "tighten_filters"
    if tp_rate is not None and tp_rate >= 55:
        return "keep_priority"
    return "keep"
