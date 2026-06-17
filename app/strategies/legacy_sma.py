"""SMA クロスオーバー戦略（バックテスト互換含む）。"""

from __future__ import annotations

from typing import Any

from app.schemas.signal import SignalResult
from app.strategies.filters import extract
from app.strategies.indicators import compute_sma


def evaluate_sma_crossover(
    symbol: str,
    prices: list[float],
    strategy_name: str,
    short_window: int = 5,
    long_window: int = 20,
) -> SignalResult:
    """SMA クロスオーバーを判定する（バックテスト用・終値リスト直接入力）。

    バックテスト等で終値リストのみから判定したい場合に利用する後方互換 API。
    ライブ運用では candles ベースの evaluator を使用すること。

    Args:
        symbol: 銘柄コード。
        prices: 終値の時系列。
        strategy_name: 戦略の表示名。
        short_window: 短期 MA の期間。
        long_window: 長期 MA の期間。

    Returns:
        シグナル判定結果。
    """
    short_ma = compute_sma(prices, short_window)
    long_ma = compute_sma(prices, long_window)
    latest_price = prices[-1] if prices else None

    if short_ma is None or long_ma is None:
        return SignalResult(
            symbol=symbol,
            signal="HOLD",
            short_ma=short_ma,
            long_ma=long_ma,
            latest_price=latest_price,
            strategy_name=strategy_name,
            message=f"Insufficient data: need {long_window} candles, got {len(prices)}.",
        )

    prev_short = compute_sma(prices[:-1], short_window)
    prev_long = compute_sma(prices[:-1], long_window)

    # 前足と現足の MA 関係でクロスを検出
    if prev_short is not None and prev_long is not None:
        if prev_short <= prev_long and short_ma > long_ma:
            return SignalResult(
                symbol=symbol, signal="BUY",
                short_ma=round(short_ma, 4), long_ma=round(long_ma, 4),
                latest_price=latest_price, strategy_name=strategy_name,
                score=0.5, message="Golden cross detected.",
            )
        if prev_short >= prev_long and short_ma < long_ma:
            return SignalResult(
                symbol=symbol, signal="SELL",
                short_ma=round(short_ma, 4), long_ma=round(long_ma, 4),
                latest_price=latest_price, strategy_name=strategy_name,
                score=0.5, message="Dead cross detected.",
            )

    direction = "above" if short_ma > long_ma else "below"
    return SignalResult(
        symbol=symbol, signal="HOLD",
        short_ma=round(short_ma, 4), long_ma=round(long_ma, 4),
        latest_price=latest_price, strategy_name=strategy_name,
        message=f"Short MA {direction} Long MA. No crossover.",
    )


def run_legacy_sma(symbol: str, candles: list[dict], strategy_name: str, **params: Any) -> SignalResult:
    """新シグネチャ用の旧 SMA evaluator ラッパ。

    candles から終値を抽出し evaluate_sma_crossover に委譲する。

    Args:
        symbol: 銘柄コード。
        candles: ローソク足データ。
        strategy_name: 戦略の表示名。
        **params: short_window / long_window 等。

    Returns:
        シグナル判定結果。
    """
    closes = extract(candles, "close")
    return evaluate_sma_crossover(
        symbol=symbol,
        prices=closes,
        strategy_name=strategy_name,
        short_window=int(params.get("short_window", 5)),
        long_window=int(params.get("long_window", 20)),
    )
