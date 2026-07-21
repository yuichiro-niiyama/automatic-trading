"""監視銘柄の各戦略・各フィルタを実データで検証する。

目的:
- TypeError 等のバグが残っていないか
- フィルタ計算が本当に正しい値で判定しているか
- どの段階（evaluator / volume / atr / trend）で弾かれているか
を一目でわかる表として出力する。
"""
from __future__ import annotations

import os
import sys
from typing import Optional

sys.path.append(os.getcwd())

from app.core.config import get_settings
from app.core.database import SessionLocal, ensure_session_factory
from app.models import (  # noqa: F401 — SQLAlchemy relationship 解決用
    strategy_config,
    strategy_set,
    watchlist_item,
)
from app.repositories.strategy_set_repository import StrategySetRepository
from app.services.broker.service import BrokerService
from app.clients.moomoo_client import MoomooClient
from app.domain.trading_profile import TradingProfile
from app.services.signal.service import (
    _COMMON_FILTER_PARAM_KEYS,
    _STRATEGY_EVALUATORS,
    _apply_common_filters,
    _estimate_candle_count,
    _extract,
    compute_atr,
    compute_ema,
)
from app.services.trading.order_sizing import ORDER_SIZING_PARAM_KEYS


def _vol_diag(candles, multiplier, lookback=20):
    volumes = _extract(candles, "volume")
    if len(volumes) < lookback + 2:
        return f"data<{lookback + 2}"
    avg = sum(volumes[-(lookback + 2):-2]) / lookback
    last = volumes[-2]
    ratio = last / avg if avg > 0 else 0.0
    ok = "OK" if last >= avg * multiplier else "NG"
    return f"{ok} last={last:.0f} avg={avg:.0f} ratio={ratio:.2f}x req>={multiplier}x"


def _atr_diag(candles, max_atr_pct):
    highs = _extract(candles, "high")
    lows = _extract(candles, "low")
    closes = _extract(candles, "close")
    atr = compute_atr(highs, lows, closes, 14)
    if atr is None or not closes or closes[-1] <= 0:
        return "no-data"
    pct = atr / closes[-1] * 100
    ok = "OK" if pct <= max_atr_pct else "NG"
    return f"{ok} atr%={pct:.2f} max={max_atr_pct}"


def _trend_diag(candles, signal, window):
    closes = _extract(candles, "close")
    ema = compute_ema(closes, window)
    if ema is None or not closes:
        return "no-data"
    last = closes[-1]
    if signal == "BUY":
        ok = "OK" if last > ema else "NG"
    elif signal == "SELL":
        ok = "OK" if last < ema else "NG"
    else:
        ok = "-"
    return f"{ok} last={last:.2f} ema{window}={ema:.2f}"


def main():
    ensure_session_factory()
    settings = get_settings()
    db = SessionLocal()
    try:
        active = StrategySetRepository(db).get_active()
        if active is None:
            print("有効な戦略セットがありません。")
            return
        detail = StrategySetRepository(db).get_detail(active.id)
        if detail is None:
            print(f"戦略セット詳細を取得できません: {active.name}")
            return

        watchlist = [
            link.watchlist_item
            for link in (detail.symbols or [])
            if link.enabled and link.watchlist_item is not None
        ]
        strategies = [
            link.strategy_config
            for link in (detail.strategies or [])
            if link.enabled and link.strategy_config is not None
        ]

        print(f"=== Strategy set: {detail.name}")
        print(f"=== Symbols: {[w.symbol for w in watchlist]}")
        print(f"=== Strategies: {[(s.name, s.strategy_type) for s in strategies]}")
        print()

        if not watchlist or not strategies:
            print("銘柄または戦略が空です。")
            return

        client = MoomooClient(settings.moomoo_opend_host, settings.moomoo_opend_port)
        profile = TradingProfile.create(client, settings)
        broker = BrokerService(client, profile)

        for st in strategies:
            params = dict(st.parameters)
            ktype = params.get("ktype", "K_5M")
            count = _estimate_candle_count(st.strategy_type, params)
            volume_mul = float(params.get("volume_multiplier", 1.0))
            max_atr = float(params.get("max_atr_pct", 3.0))
            trend_w = int(params.get("trend_window", 50))

            print(f"\n--- Strategy: {st.name} (type={st.strategy_type}, ktype={ktype}, need_count={count}) ---")
            print(f"    filters: volume_multiplier={volume_mul}, max_atr_pct={max_atr}, trend_window={trend_w}")

            requests = [(w.symbol, ktype, count) for w in watchlist]
            results = broker.get_market_candles_batch(requests)

            evaluator = _STRATEGY_EVALUATORS.get(st.strategy_type)
            if evaluator is None:
                print(f"    !!! Unknown strategy type: {st.strategy_type}")
                continue

            evaluator_params = {
                k: v for k, v in params.items()
                if k not in _COMMON_FILTER_PARAM_KEYS
                and k not in ORDER_SIZING_PARAM_KEYS
                and k != "ktype"
            }

            for w, cr in zip(watchlist, results):
                if cr is None or cr.status != "ok":
                    print(f"    {w.symbol}: candle FAIL ({cr.message if cr else 'no-result'})")
                    continue

                candles = cr.rows
                # 一次判定
                try:
                    primary = evaluator(
                        symbol=w.symbol,
                        candles=candles,
                        strategy_name=st.name,
                        **evaluator_params,
                    )
                except TypeError:
                    closes = _extract(candles, "close")
                    primary = evaluator(
                        symbol=w.symbol,
                        prices=closes,
                        strategy_name=st.name,
                        **evaluator_params,
                    )
                except Exception as exc:
                    print(f"    {w.symbol}: !!! evaluator EXCEPTION: {exc}")
                    continue

                # フィルタ単体検算
                vol_d = _vol_diag(candles, volume_mul)
                atr_d = _atr_diag(candles, max_atr)
                trend_d = _trend_diag(candles, primary.signal, trend_w)

                # 実際にフィルタを通す
                filtered = _apply_common_filters(primary, candles, params=params)

                tag = f"{primary.signal}->{filtered.signal}"
                print(f"    {w.symbol}: candles={len(candles):>3} {tag:<12} | vol[{vol_d}] | atr[{atr_d}] | trend[{trend_d}]")
                if primary.signal != "HOLD":
                    print(f"        primary_msg : {primary.message}")
                    if filtered.signal == "HOLD":
                        print(f"        filtered_msg: {filtered.message}")
    finally:
        db.close()


if __name__ == "__main__":
    main()
