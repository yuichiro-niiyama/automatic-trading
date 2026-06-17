"""建玉ロット（エントリー注文ID）と決済の明示的紐付け。

時系列 FIFO のみに頼らず、決済イベント details.closed_lots に
entry_broker_order_id を永続化して突合する。
"""

from __future__ import annotations

from typing import Any, Optional

from app.models.trade_analytics_event import TradeAnalyticsEvent


def entry_lot_id(entry: TradeAnalyticsEvent) -> str:
    """エントリー約定のロット識別子（= 建玉注文の broker_order_id）。

    Args:
        entry: エントリー約定イベント。

    Returns:
        broker_order_id またはフォールバック ID。
    """
    if entry.broker_order_id:
        return str(entry.broker_order_id)
    # レガシー: details 内の ID を参照
    details = entry.details or {}
    bid = details.get("broker_order_id") or details.get("position_lot_id")
    if bid:
        return str(bid)
    if entry.id is not None:
        return str(entry.id)
    return f"mem:{id(entry)}"


def closed_lots_from_exit(exit_event: TradeAnalyticsEvent) -> list[dict[str, Any]]:
    """決済イベントに記録された closed_lots を返す。

    Args:
        exit_event: 決済イベント。

    Returns:
        正規化済み closed_lots リスト（entry_broker_order_id, qty）。
    """
    details = exit_event.details or {}
    raw = details.get("closed_lots")
    if not isinstance(raw, list):
        return []
    out: list[dict[str, Any]] = []
    for row in raw:
        if not isinstance(row, dict):
            continue
        lot_id = row.get("entry_broker_order_id") or row.get("position_lot_id")
        qty = float(row.get("qty") or 0)
        if lot_id and qty > 0:
            out.append({
                "entry_broker_order_id": str(lot_id),
                "qty": qty,
            })
    return out


def _entry_qty(entry: TradeAnalyticsEvent) -> float:
    """エントリー約定の株数を float で返す。

    Args:
        entry: エントリー約定イベント。

    Returns:
        qty。None の場合は 0.0。
    """
    return float(entry.qty) if entry.qty is not None else 0.0


def _exit_qty(exit_event: TradeAnalyticsEvent) -> float:
    """決済イベントの株数を float で返す。

    Args:
        exit_event: 決済イベント。

    Returns:
        qty。None の場合は 0.0。
    """
    return float(exit_event.qty) if exit_event.qty is not None else 0.0


def build_open_lot_remaining(
    entry_fills: list[TradeAnalyticsEvent],
    exit_events: list[TradeAnalyticsEvent],
) -> dict[str, dict[str, Any]]:
    """エントリーごとの未決済株数を計算する。

    Args:
        entry_fills: エントリー約定一覧。
        exit_events: 決済イベント一覧。

    Returns:
        lot_id -> {"entry": event, "remaining": float} の dict。
    """
    lots: dict[str, dict[str, Any]] = {}
    # 全エントリーをロット辞書に登録
    for ent in entry_fills:
        qty = _entry_qty(ent)
        if qty <= 0:
            continue
        lid = entry_lot_id(ent)
        lots[lid] = {"entry": ent, "remaining": qty}

    for ex in sorted(exit_events, key=lambda e: e.created_at or 0):
        explicit = closed_lots_from_exit(ex)
        if explicit:
            # 明示紐付け: closed_lots に従って残量を減算
            for row in explicit:
                lid = str(row["entry_broker_order_id"])
                take = float(row["qty"])
                if lid in lots:
                    lots[lid]["remaining"] = max(0.0, float(lots[lid]["remaining"]) - take)
            continue
        # レガシー: closed_lots 未設定の決済は FIFO で充当（修復用）
        need = _exit_qty(ex)
        if need <= 0:
            continue
        for lid in sorted(lots.keys(), key=lambda k: lots[k]["entry"].created_at or 0):
            if need <= 1e-9:
                break
            rem = float(lots[lid]["remaining"])
            if rem <= 1e-9:
                continue
            take = min(need, rem)
            lots[lid]["remaining"] = rem - take
            need -= take

    return lots


def plan_closed_lots(
    entry_fills: list[TradeAnalyticsEvent],
    exit_events: list[TradeAnalyticsEvent],
    *,
    close_qty: float,
) -> list[dict[str, Any]]:
    """新規決済が閉じるロットを FIFO で計画する（DB 書き込み前）。

    Args:
        entry_fills: エントリー約定一覧。
        exit_events: 既存の決済イベント一覧。
        close_qty: 今回閉じる株数。

    Returns:
        closed_lots 形式の dict リスト。close_qty <= 0 のとき空リスト。
    """
    if close_qty <= 0:
        return []
    open_state = build_open_lot_remaining(entry_fills, exit_events)
    # 建玉時刻の古い順に充当
    ordered = sorted(
        open_state.items(),
        key=lambda item: item[1]["entry"].created_at or 0,
    )
    planned: list[dict[str, Any]] = []
    remaining = float(close_qty)
    for lid, state in ordered:
        if remaining <= 1e-9:
            break
        open_qty = float(state["remaining"])
        if open_qty <= 1e-9:
            continue
        take = min(remaining, open_qty)
        ent = state["entry"]
        planned.append({
            "entry_broker_order_id": lid,
            "qty": take,
            "entry_strategy": ent.strategy_name,
            "entry_at": ent.created_at.isoformat() if ent.created_at else None,
        })
        remaining -= take
    return planned


def match_round_trips_by_lots(
    entry_fills: list[TradeAnalyticsEvent],
    exit_events: list[TradeAnalyticsEvent],
    *,
    direction: str,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """closed_lots（明示紐付け）優先で建玉と決済を突合する。

    Args:
        entry_fills: エントリー約定一覧。
        exit_events: 決済イベント一覧。
        direction: "long" または "short"。

    Returns:
        (matched_trips, unmatched_entries) のタプル。
    """
    dir_label = "ロング" if direction == "long" else "ショート"
    entry_by_lot = {entry_lot_id(e): e for e in entry_fills if _entry_qty(e) > 0}
    lot_remaining = {lid: _entry_qty(ent) for lid, ent in entry_by_lot.items()}
    matched: list[dict[str, Any]] = []

    for ex in sorted(exit_events, key=lambda e: e.created_at or 0):
        explicit = closed_lots_from_exit(ex)
        if explicit:
            rows = explicit
        else:
            # レガシー決済: 当時の未決済ロットへ FIFO 充当
            rows = []
            need = _exit_qty(ex)
            for lid, ent in sorted(
                entry_by_lot.items(),
                key=lambda x: x[1].created_at or 0,
            ):
                if need <= 1e-9:
                    break
                rem = float(lot_remaining.get(lid, 0))
                if rem <= 1e-9:
                    continue
                take = min(need, rem)
                rows.append({"entry_broker_order_id": lid, "qty": take})
                need -= take

        for row in rows:
            lid = str(row["entry_broker_order_id"])
            take = float(row["qty"])
            if take <= 0 or lid not in entry_by_lot:
                continue
            ent = entry_by_lot[lid]
            lot_remaining[lid] = max(0.0, float(lot_remaining.get(lid, 0)) - take)
            matched.append({
                "direction": direction,
                "direction_label": dir_label,
                "symbol": ent.symbol or "",
                "entry_at": ent.created_at.isoformat() if ent.created_at else None,
                "exit_at": ex.created_at.isoformat() if ex.created_at else None,
                "entry_strategy": ent.strategy_name,
                "entry_broker_order_id": lid,
                "exit_broker_order_id": ex.broker_order_id,
                "exit_kind": ex.event_type,
                "exit_event_type": ex.event_type,
                "qty": take,
            })

    # 残量があるロットは未決済として列挙
    unmatched: list[dict[str, Any]] = []
    for lid, ent in entry_by_lot.items():
        rem = float(lot_remaining.get(lid, 0))
        if rem <= 1e-9:
            continue
        unmatched.append({
            "direction": direction,
            "direction_label": dir_label,
            "symbol": ent.symbol or "",
            "entry_at": ent.created_at.isoformat() if ent.created_at else None,
            "entry_broker_order_id": lid,
            "strategy_name": ent.strategy_name,
            "qty": rem,
            "status": "exit_not_recorded",
        })

    return matched, unmatched


def open_lot_qty(
    entry_fills: list[TradeAnalyticsEvent],
    exit_events: list[TradeAnalyticsEvent],
) -> float:
    """未決済ロットの合計株数。

    Args:
        entry_fills: エントリー約定一覧。
        exit_events: 決済イベント一覧。

    Returns:
        全ロットの remaining 合計。
    """
    state = build_open_lot_remaining(entry_fills, exit_events)
    return sum(float(s["remaining"]) for s in state.values())
