"""取引ループの静的ヘルパー。TradingLoop から切り出した。"""

from types import SimpleNamespace
from typing import Optional

def build_watchlist_from_set(active_set) -> list:
    """アクティブセットの有効銘柄から watchlist 互換のリストを構築する。

    Args:
        active_set: StrategySet ORM（symbols リレーション付き）。

    Returns:
        SimpleNamespace(symbol, name, market, enabled) のリスト。
    """
    items = [s for s in active_set.symbols if s.enabled]
    result: list = []
    # watchlist_item リレーションからループ互換オブジェクトを組み立て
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


def materialize_strategy_set_bundle(active_set) -> tuple[list, list]:
    """StrategySet ORM をセッション内で watchlist/strategies リストへ変換する。

    Args:
        active_set: StrategySet ORM（symbols / strategies を Eager Load 済みであること）。

    Returns:
        (watchlist, strategies) のタプル。build_*_from_set と同形式の SimpleNamespace リスト。
    """
    return (
        build_watchlist_from_set(active_set),
        build_strategies_from_set(active_set),
    )


def build_strategies_from_set(active_set) -> list:
    """アクティブセットの有効戦略から StrategyConfig 互換のリストを構築する。

    Args:
        active_set: StrategySet ORM（strategies リレーション付き）。

    Returns:
        SimpleNamespace(name, strategy_type, parameters, enabled) のリスト。
    """
    items = [s for s in active_set.strategies if s.enabled]
    result: list = []
    # strategy_config リレーションから評価用パラメータを展開
    for it in items:
        cfg = it.strategy_config
        if cfg is None:
            continue
        result.append(SimpleNamespace(
            name=cfg.name,
            strategy_type=cfg.strategy_type,
            parameters=dict(cfg.parameters or {}),
            enabled=True,
        ))
    return result


def snapshot_positions(
    broker_resp,
) -> tuple[dict[str, SimpleNamespace], dict[str, float], Optional[list[dict]]]:
    """ブローカーポジション応答をループ用の辞書に変換する。

    Args:
        broker_resp: broker.get_positions() の応答オブジェクト。

    Returns:
        (symbol→SimpleNamespace(qty), symbol→nominal_price, 生ポジション行 or None) のタプル。
    """
    positions_all: dict[str, SimpleNamespace] = {}
    price_by_symbol: dict[str, float] = {}
    rows: Optional[list[dict]] = None
    if broker_resp.status == "ok":
        rows = broker_resp.positions
        # qty!=0 の建玉のみ辞書化し、時価も別途保持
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
    """銘柄あたり最大1シグナルだけ実行対象にする（二重エントリー防止の最終関門）。

    同一銘柄に複数戦略がシグナルを出した場合、score が最も高いものを採用する。

    Args:
        eval_targets: 評価対象（symbol 等を含む辞書）のリスト。
        results: SignalService 評価結果のリスト（eval_targets と同順）。

    Returns:
        (target, result) のタプルリスト（銘柄ごとに最大1件）。
    """
    best_by_symbol: dict[str, tuple[dict, object]] = {}
    for tgt, result in zip(eval_targets, results):
        # BUY/SELL 以外は実行対象外
        if result.signal not in ("BUY", "SELL"):
            continue
        sym = tgt["symbol"]
        cur = best_by_symbol.get(sym)
        # スコアが高いシグナルを優先採用
        if cur is None or (result.score or 0.0) > (cur[1].score or 0.0):
            best_by_symbol[sym] = (tgt, result)
    return list(best_by_symbol.values())
