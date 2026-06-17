"""Opening Range Breakout 戦略 evaluator。"""

from __future__ import annotations

from app.schemas.signal import SignalResult
from app.strategies.filters import _f, last_close, today_intraday_candles


def evaluate_orb_breakout(
    symbol: str,
    candles: list[dict],
    strategy_name: str,
    opening_minutes: int = 30,
    candle_minutes: int = 5,
) -> SignalResult:
    """寄付き Opening Range Breakout（ORB）戦略。

    当日寄付き後 opening_minutes 分のレンジ高安をブレイクしたら順張り。
    レンジ確定前は HOLD。

    Args:
        symbol: 銘柄コード。
        candles: ローソク足データ（5分足想定）。
        strategy_name: 戦略の表示名。
        opening_minutes: オープニングレンジを形成する分数。
        candle_minutes: ローソク足の分数（例：5分足なら 5）。

    Returns:
        シグナル判定結果。
    """
    intraday = today_intraday_candles(candles)
    # オープニングレンジ確定に必要な本数（例: 30分÷5分足=6本）
    bars_for_range = max(1, opening_minutes // max(candle_minutes, 1))
    if len(intraday) <= bars_for_range:
        last = last_close(candles)
        return SignalResult(
            symbol=symbol, signal="HOLD", latest_price=last,
            strategy_name=strategy_name,
            message=f"Building opening range ({len(intraday)}/{bars_for_range}).",
        )

    range_bars = intraday[:bars_for_range]
    highs = [_f(b.get("high")) for b in range_bars]
    lows = [_f(b.get("low")) for b in range_bars]
    # レンジ高安を算出（欠損行は除外）
    highs_clean = [h for h in highs if h is not None]
    lows_clean = [low for low in lows if low is not None]
    if not highs_clean or not lows_clean:
        last = last_close(candles)
        return SignalResult(
            symbol=symbol, signal="HOLD", latest_price=last,
            strategy_name=strategy_name, message="Opening range unavailable.",
        )
    or_high = max(highs_clean)
    or_low = min(lows_clean)
    last = _f(intraday[-1].get("close"))
    if last is None:
        return SignalResult(
            symbol=symbol, signal="HOLD", latest_price=last,
            strategy_name=strategy_name, message="No latest close.",
        )

    or_width = or_high - or_low
    # レンジ上抜け / 下抜けで順張りシグナル（幅ゼロは無効）
    if last > or_high and or_width > 0:
        score = min(0.9, 0.5 + (last - or_high) / or_width * 0.4)
        return SignalResult(
            symbol=symbol, signal="BUY",
            orb_high=round(or_high, 2), orb_low=round(or_low, 2),
            latest_price=last, strategy_name=strategy_name,
            score=round(score, 3),
            message=f"Break above opening range high ({round(or_high, 2)}).",
        )
    if last < or_low and or_width > 0:
        score = min(0.9, 0.5 + (or_low - last) / or_width * 0.4)
        return SignalResult(
            symbol=symbol, signal="SELL",
            orb_high=round(or_high, 2), orb_low=round(or_low, 2),
            latest_price=last, strategy_name=strategy_name,
            score=round(score, 3),
            message=f"Break below opening range low ({round(or_low, 2)}).",
        )
    return SignalResult(
        symbol=symbol, signal="HOLD",
        orb_high=round(or_high, 2), orb_low=round(or_low, 2),
        latest_price=last, strategy_name=strategy_name,
        message="Inside opening range.",
    )
