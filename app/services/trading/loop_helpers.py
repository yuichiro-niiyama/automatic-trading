"""取引ループの静的ヘルパー。TradingLoop から切り出した。"""

from types import SimpleNamespace
from typing import Optional


def build_watchlist_from_set(active_set) -> list:
    """アクティブセットの有効銘柄から watchlist 互換のリストを構築する。"""
    items = [s for s in active_set.symbols if s.enabled]
    result: list = []
    for it in items:
        w = it.watchlist_item
        if w is None:
            continue
        result.append(SimpleNamespace(
            symbol=w.symbol,
            name=w.name,
            market=w.market,
            enabled=True,
        ))
    return result


def build_strategies_from_set(active_set) -> list:
    """アクティブセットの有効戦略から StrategyConfig 互換のリストを構築する。"""
    items = [s for s in active_set.strategies if s.enabled]
    result: list = []
    for it in items:
        cfg = it.strategy_config
        if cfg is None:
            continue
        result.append(SimpleNamespace(
            name=cfg.name,
            strategy_type=cfg.strategy_type,
            parameters=cfg.parameters,
            enabled=True,
        ))
    return result


def snapshot_positions(
    broker_resp,
) -> tuple[dict[str, SimpleNamespace], dict[str, float], Optional[list[dict]]]:
    """ブローカーポジション応答をループ用の辞書に変換する。"""
    positions_all: dict[str, SimpleNamespace] = {}
    price_by_symbol: dict[str, float] = {}
    rows: Optional[list[dict]] = None
    if broker_resp.status == "ok":
        rows = broker_resp.positions
        for bp in broker_resp.positions:
            sym = str(bp.get("code", ""))
            qty = float(bp.get("qty", 0) or 0)
            if qty != 0 and sym:
                positions_all[sym] = SimpleNamespace(symbol=sym, qty=qty)
            nominal_price = float(bp.get("nominal_price", 0) or 0)
            if sym and nominal_price > 0:
                price_by_symbol[sym] = nominal_price
    return positions_all, price_by_symbol, rows


def pick_one_signal_per_symbol(
    eval_targets: list[dict],
    results: list,
) -> list[tuple[dict, object]]:
    """銘柄あたり最大1シグナルだけ実行対象にする（二重エントリー防止の最終関門）。"""
    best_by_symbol: dict[str, tuple[dict, object]] = {}
    for tgt, result in zip(eval_targets, results):
        if result.signal not in ("BUY", "SELL"):
            continue
        sym = tgt["symbol"]
        cur = best_by_symbol.get(sym)
        if cur is None or (result.score or 0.0) > (cur[1].score or 0.0):
            best_by_symbol[sym] = (tgt, result)
    return list(best_by_symbol.values())
