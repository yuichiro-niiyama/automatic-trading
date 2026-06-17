"""EMA 押し目・戻り売り戦略 evaluator。"""

from __future__ import annotations

from app.schemas.signal import SignalResult
from app.strategies.filters import extract
from app.strategies.indicators import compute_ema


def evaluate_ema_pullback(
    symbol: str,
    candles: list[dict],
    strategy_name: str,
    fast_ema: int = 20,
    slow_ema: int = 50,
    pullback_pct: float = 0.4,
) -> SignalResult:
    """EMA トレンド方向への押し目買い／戻り売り。

    fast_ema が slow_ema を上回り上昇トレンド中で、終値が fast_ema 付近まで
    押し戻したら BUY。逆も同様で SELL。

    Args:
        symbol: 銘柄コード。
        candles: ローソク足データ。
        strategy_name: 戦略の表示名。
        fast_ema: 短期 EMA の期間。
        slow_ema: 長期 EMA の期間。
        pullback_pct: fast_ema との接近許容率（%）。

    Returns:
        シグナル判定結果。
    """
    closes = extract(candles, "close")
    latest_price = closes[-1] if closes else None
    fast = compute_ema(closes, fast_ema)
    slow = compute_ema(closes, slow_ema)
    if fast is None or slow is None or latest_price is None:
        return SignalResult(
            symbol=symbol, signal="HOLD", latest_price=latest_price,
            strategy_name=strategy_name,
            message=f"Insufficient data: need {slow_ema} candles.",
        )

    distance_pct = abs(latest_price - fast) / fast * 100.0 if fast > 0 else 100.0
    # fast_ema からの乖離が pullback_pct 以内なら「押し目/戻り」候補
    near_fast = distance_pct <= pullback_pct

    if fast > slow and near_fast and latest_price >= fast:
        score = max(0.4, 0.8 - distance_pct / max(pullback_pct, 0.01) * 0.3)
        return SignalResult(
            symbol=symbol, signal="BUY",
            ema_value=round(fast, 4),
            latest_price=latest_price, strategy_name=strategy_name,
            score=round(score, 3),
            message=f"Uptrend pullback to EMA{fast_ema} ({round(distance_pct, 2)}%).",
        )
    if fast < slow and near_fast and latest_price <= fast:
        score = max(0.4, 0.8 - distance_pct / max(pullback_pct, 0.01) * 0.3)
        return SignalResult(
            symbol=symbol, signal="SELL",
            ema_value=round(fast, 4),
            latest_price=latest_price, strategy_name=strategy_name,
            score=round(score, 3),
            message=f"Downtrend rebound to EMA{fast_ema} ({round(distance_pct, 2)}%).",
        )
    return SignalResult(
        symbol=symbol, signal="HOLD",
        ema_value=round(fast, 4),
        latest_price=latest_price, strategy_name=strategy_name,
        message="No pullback setup.",
    )
