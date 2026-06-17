"""VWAP 逆張り戦略 evaluator。"""

from __future__ import annotations

from app.schemas.signal import SignalResult
from app.strategies.filters import _f, last_close, today_intraday_candles


def evaluate_vwap_reversion(
    symbol: str,
    candles: list[dict],
    strategy_name: str,
    deviation_sigma: float = 1.5,
) -> SignalResult:
    """当日 VWAP からの乖離で逆張りエントリーする。

    当日の累積出来高加重平均価格（VWAP）と、当日終値の標準偏差から
    バンドを作り、価格が下バンドを割れたら BUY、上バンドを抜けたら SELL。

    Args:
        symbol: 銘柄コード。
        candles: ローソク足データ（複数日含む可）。
        strategy_name: 戦略の表示名。
        deviation_sigma: バンド幅（VWAP からの σ 倍数）。

    Returns:
        シグナル判定結果。
    """
    intraday = today_intraday_candles(candles)
    if len(intraday) < 5:
        last = last_close(candles)
        return SignalResult(
            symbol=symbol, signal="HOLD", latest_price=last,
            strategy_name=strategy_name,
            message="Not enough intraday candles for VWAP.",
        )

    cum_vol = 0.0
    cum_pv = 0.0
    typical_prices: list[float] = []
    # 当日足から出来高加重平均（VWAP）と typical price の分散を算出
    for c in intraday:
        h = _f(c.get("high"))
        low = _f(c.get("low"))
        cl = _f(c.get("close"))
        v = _f(c.get("volume"))
        if h is None or low is None or cl is None or v is None or v <= 0:
            continue
        typical = (h + low + cl) / 3.0
        cum_pv += typical * v
        cum_vol += v
        typical_prices.append(typical)

    if cum_vol <= 0 or not typical_prices:
        last = last_close(candles)
        return SignalResult(
            symbol=symbol, signal="HOLD", latest_price=last,
            strategy_name=strategy_name,
            message="VWAP unavailable (zero volume).",
        )
    vwap = cum_pv / cum_vol
    mean = sum(typical_prices) / len(typical_prices)
    variance = sum((p - mean) ** 2 for p in typical_prices) / len(typical_prices)
    std = variance ** 0.5
    # VWAP ± deviation_sigma * σ のバンドで逆張り判定
    upper_band = vwap + deviation_sigma * std
    lower_band = vwap - deviation_sigma * std
    last = _f(intraday[-1].get("close"))

    if last is None:
        return SignalResult(
            symbol=symbol, signal="HOLD", latest_price=last,
            strategy_name=strategy_name, message="No latest close.",
        )
    if last <= lower_band:
        gap = (lower_band - last) / max(std, 1e-6)
        score = min(0.9, 0.4 + min(gap, 2.0) * 0.25)
        return SignalResult(
            symbol=symbol, signal="BUY",
            vwap_value=round(vwap, 4),
            latest_price=last, strategy_name=strategy_name,
            score=round(score, 3),
            message=f"Below VWAP -{deviation_sigma}σ.",
        )
    if last >= upper_band:
        gap = (last - upper_band) / max(std, 1e-6)
        score = min(0.9, 0.4 + min(gap, 2.0) * 0.25)
        return SignalResult(
            symbol=symbol, signal="SELL",
            vwap_value=round(vwap, 4),
            latest_price=last, strategy_name=strategy_name,
            score=round(score, 3),
            message=f"Above VWAP +{deviation_sigma}σ.",
        )
    return SignalResult(
        symbol=symbol, signal="HOLD",
        vwap_value=round(vwap, 4),
        latest_price=last, strategy_name=strategy_name,
        message="Within VWAP band.",
    )
