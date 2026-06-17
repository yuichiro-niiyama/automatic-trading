"""純関数：基本指標計算。"""

from __future__ import annotations

from typing import Optional


def compute_sma(prices: list[float], window: int) -> Optional[float]:
    """末尾 window 件の単純移動平均を計算する。

    Args:
        prices: 時系列価格リスト（末尾が最新）。
        window: 移動平均の期間。

    Returns:
        移動平均値。データ不足または window <= 0 の場合は None。
    """
    if len(prices) < window or window <= 0:
        return None
    # 直近 window 本の算術平均
    return sum(prices[-window:]) / window


def compute_ema(prices: list[float], window: int) -> Optional[float]:
    """指数移動平均（EMA）を計算する。

    Args:
        prices: 時系列価格リスト（末尾が最新）。
        window: EMA の期間。

    Returns:
        EMA値。データ不足の場合は None。
    """
    if len(prices) < window or window <= 0:
        return None
    multiplier = 2.0 / (window + 1)
    ema = sum(prices[:window]) / window  # 初期値はSMA
    # 残りの価格で EMA を逐次更新
    for price in prices[window:]:
        ema = (price - ema) * multiplier + ema
    return ema


def compute_rsi(prices: list[float], window: int = 14) -> Optional[float]:
    """Relative Strength Index を計算する。

    Args:
        prices: 時系列価格リスト（末尾が最新）。
        window: RSI の期間（デフォルト14）。

    Returns:
        RSI値（0-100）。データ不足の場合は None。
    """
    if len(prices) < window + 1:
        return None
    # 直近 window 本の上昇幅・下落幅を単純平均して RSI を算出
    gains, losses = 0.0, 0.0
    for i in range(-window, 0):
        diff = prices[i] - prices[i - 1]
        if diff > 0:
            gains += diff
        else:
            losses += -diff
    avg_gain = gains / window
    avg_loss = losses / window
    if avg_loss == 0:
        return 100.0
    rs = avg_gain / avg_loss
    return 100.0 - (100.0 / (1.0 + rs))


def compute_bollinger(
    prices: list[float], window: int = 20, num_std: float = 2.0
) -> Optional[tuple[float, float, float]]:
    """ボリンジャーバンドを計算する。

    Args:
        prices: 時系列価格リスト（末尾が最新）。
        window: 移動平均の期間（デフォルト20）。
        num_std: 標準偏差の倍率（デフォルト2.0）。

    Returns:
        (upper, middle, lower) のタプル。データ不足の場合は None。
    """
    if len(prices) < window:
        return None
    # 直近 window 本の SMA と標準偏差から上下バンドを算出
    middle = sum(prices[-window:]) / window
    variance = sum((p - middle) ** 2 for p in prices[-window:]) / window
    std = variance ** 0.5
    return (middle + num_std * std, middle, middle - num_std * std)


def compute_macd(
    prices: list[float], fast: int = 12, slow: int = 26, signal_period: int = 9
) -> Optional[tuple[float, float, float]]:
    """MACDを計算する。

    Args:
        prices: 時系列価格リスト（末尾が最新）。
        fast: 短期EMAの期間（デフォルト12）。
        slow: 長期EMAの期間（デフォルト26）。
        signal_period: シグナル線の期間（デフォルト9）。

    Returns:
        (macd_line, signal_line, histogram) のタプル。データ不足の場合は None。
    """
    if len(prices) < slow + signal_period:
        return None
    # 直近 (slow + signal_period) 本で MACD 線を逐次更新し、シグナル線を EMA で追従
    subset = prices[-(slow + signal_period):]
    multiplier_fast = 2.0 / (fast + 1)
    multiplier_slow = 2.0 / (slow + 1)
    multiplier_sig = 2.0 / (signal_period + 1)

    ema_fast = sum(subset[:fast]) / fast
    ema_slow = sum(subset[:slow]) / slow
    macd_values: list[float] = []
    for i in range(max(fast, slow), len(subset)):
        ema_fast = (subset[i] - ema_fast) * multiplier_fast + ema_fast
        ema_slow = (subset[i] - ema_slow) * multiplier_slow + ema_slow
        macd_values.append(ema_fast - ema_slow)

    if len(macd_values) < signal_period:
        return None
    macd_line = macd_values[-1]
    ema_signal = sum(macd_values[:signal_period]) / signal_period
    for v in macd_values[signal_period:]:
        ema_signal = (v - ema_signal) * multiplier_sig + ema_signal
    histogram = macd_line - ema_signal
    return (macd_line, ema_signal, histogram)


def compute_atr(
    highs: list[float], lows: list[float], closes: list[float], window: int = 14
) -> Optional[float]:
    """Average True Range（平均真の値幅）を計算する。

    Args:
        highs: 高値の時系列。
        lows: 安値の時系列。
        closes: 終値の時系列。
        window: ATR の期間（デフォルト14）。

    Returns:
        ATR 値。データ不足の場合は None。
    """
    if len(highs) < window + 1 or len(lows) < window + 1 or len(closes) < window + 1:
        return None
    # True Range = max(H-L, |H-prevC|, |L-prevC|) の直近 window 本平均
    trs: list[float] = []
    for i in range(1, len(closes)):
        tr = max(
            highs[i] - lows[i],
            abs(highs[i] - closes[i - 1]),
            abs(lows[i] - closes[i - 1]),
        )
        trs.append(tr)
    if len(trs) < window:
        return None
    return sum(trs[-window:]) / window
