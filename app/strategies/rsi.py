"""RSI 逆張り戦略 evaluator。"""

from __future__ import annotations

from app.schemas.signal import SignalResult
from app.strategies.filters import extract
from app.strategies.indicators import compute_rsi


def evaluate_rsi_v2(
    symbol: str,
    candles: list[dict],
    strategy_name: str,
    window: int = 14,
    oversold: int = 25,
    overbought: int = 75,
) -> SignalResult:
    """RSI 逆張り（改良版）。RSI＋同足 EMA50 トレンドフィルタ。

    強トレンド中の逆張りを避けるため、最終的に共通フィルタの
    トレンド判定で BUY/SELL を絞り込む。

    Args:
        symbol: 銘柄コード。
        candles: ローソク足データ。
        strategy_name: 戦略の表示名。
        window: RSI 期間。
        oversold: 売られすぎ閾値。
        overbought: 買われすぎ閾値。

    Returns:
        シグナル判定結果。
    """
    closes = extract(candles, "close")
    latest_price = closes[-1] if closes else None
    rsi = compute_rsi(closes, window)
    # データ不足時は HOLD を返す
    if rsi is None:
        return SignalResult(
            symbol=symbol, signal="HOLD", latest_price=latest_price,
            strategy_name=strategy_name,
            message=f"Insufficient data: need {window + 1} candles.",
        )

    if rsi <= oversold:
        # スコアは 0.4〜0.9 の範囲で、閾値からの距離に比例。
        score = min(0.9, 0.4 + (oversold - rsi) / max(oversold, 1) * 0.5)
        return SignalResult(
            symbol=symbol, signal="BUY", rsi_value=round(rsi, 2),
            latest_price=latest_price, strategy_name=strategy_name,
            score=round(score, 3),
            message=f"RSI oversold ({round(rsi, 1)} <= {oversold}).",
        )
    if rsi >= overbought:
        # 買われすぎほどスコアを上げる（SELL 方向）
        score = min(0.9, 0.4 + (rsi - overbought) / max(100 - overbought, 1) * 0.5)
        return SignalResult(
            symbol=symbol, signal="SELL", rsi_value=round(rsi, 2),
            latest_price=latest_price, strategy_name=strategy_name,
            score=round(score, 3),
            message=f"RSI overbought ({round(rsi, 1)} >= {overbought}).",
        )
    return SignalResult(
        symbol=symbol, signal="HOLD", rsi_value=round(rsi, 2),
        latest_price=latest_price, strategy_name=strategy_name,
        message=f"RSI neutral ({round(rsi, 1)}).",
    )
