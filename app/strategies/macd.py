"""MACD 戦略 evaluator。"""

from __future__ import annotations

from app.schemas.signal import SignalResult
from app.strategies.filters import extract
from app.strategies.indicators import compute_macd


def evaluate_macd_v2(
    symbol: str,
    candles: list[dict],
    strategy_name: str,
    fast: int = 12,
    slow: int = 26,
    signal_period: int = 9,
) -> SignalResult:
    """MACD 改良版。クロス＋ゼロライン超え＋ヒストグラム拡大を要求する。

    クロスのみのダマシを避けるため、以下のすべてを満たした場合のみ発火する。
    - 直近でゴールデン/デッドクロスが発生
    - MACD 線がゼロをまたぐか同方向
    - ヒストグラムが前足より勢いを増している

    Args:
        symbol: 銘柄コード。
        candles: ローソク足データ。
        strategy_name: 戦略の表示名。
        fast: 短期 EMA の期間。
        slow: 長期 EMA の期間。
        signal_period: シグナル線の期間。

    Returns:
        シグナル判定結果。
    """
    closes = extract(candles, "close")
    latest_price = closes[-1] if closes else None
    # 現足と前足の MACD を比較してクロス・ヒストグラム拡大を検出
    cur = compute_macd(closes, fast, slow, signal_period)
    prev = compute_macd(closes[:-1], fast, slow, signal_period) if len(closes) > 1 else None
    if cur is None:
        return SignalResult(
            symbol=symbol, signal="HOLD", latest_price=latest_price,
            strategy_name=strategy_name,
            message=f"Insufficient data: need {slow + signal_period} candles.",
        )
    macd_line, signal_line, hist = cur

    if prev is not None:
        prev_macd, prev_signal, prev_hist = prev
        # ゴールデン/デッドクロスとゼロライン・ヒストグラム勢いを同時に確認
        crossed_up = prev_macd <= prev_signal and macd_line > signal_line
        crossed_down = prev_macd >= prev_signal and macd_line < signal_line
        hist_expanding_up = hist > prev_hist and hist > 0
        hist_expanding_down = hist < prev_hist and hist < 0

        if crossed_up and macd_line > 0 and hist_expanding_up:
            score = min(0.9, 0.5 + abs(hist) / max(abs(macd_line), 1e-6) * 0.4)
            return SignalResult(
                symbol=symbol, signal="BUY",
                macd_line=round(macd_line, 4), macd_signal=round(signal_line, 4),
                macd_histogram=round(hist, 4),
                latest_price=latest_price, strategy_name=strategy_name,
                score=round(score, 3),
                message="MACD bullish: cross + above-zero + histogram expanding.",
            )
        if crossed_down and macd_line < 0 and hist_expanding_down:
            score = min(0.9, 0.5 + abs(hist) / max(abs(macd_line), 1e-6) * 0.4)
            return SignalResult(
                symbol=symbol, signal="SELL",
                macd_line=round(macd_line, 4), macd_signal=round(signal_line, 4),
                macd_histogram=round(hist, 4),
                latest_price=latest_price, strategy_name=strategy_name,
                score=round(score, 3),
                message="MACD bearish: cross + below-zero + histogram expanding.",
            )

    direction = "above" if macd_line > signal_line else "below"
    return SignalResult(
        symbol=symbol, signal="HOLD",
        macd_line=round(macd_line, 4), macd_signal=round(signal_line, 4),
        macd_histogram=round(hist, 4),
        latest_price=latest_price, strategy_name=strategy_name,
        message=f"MACD {direction} signal. No qualifying setup.",
    )
