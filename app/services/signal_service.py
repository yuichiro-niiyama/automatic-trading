from app.core.config import Settings
from app.schemas.signal import SignalResult
from app.services.broker_service import BrokerService


def compute_sma(prices: list[float], window: int) -> float | None:
    """`prices` の末尾 `window` 件の単純移動平均を返す。データ不足時は None。"""
    if len(prices) < window or window <= 0:
        return None
    return sum(prices[-window:]) / window


def evaluate_sma_crossover(
    symbol: str,
    prices: list[float],
    strategy_name: str,
    short_window: int = 5,
    long_window: int = 20,
) -> SignalResult:
    """SMA クロスオーバーを判定し、BUY / SELL / HOLD を返す。

    最新足で短期 MA が長期 MA を上抜けたら BUY（ゴールデンクロス）、
    下抜けたら SELL（デッドクロス）、それ以外は HOLD。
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

    if prev_short is not None and prev_long is not None:
        if prev_short <= prev_long and short_ma > long_ma:
            return SignalResult(
                symbol=symbol,
                signal="BUY",
                short_ma=round(short_ma, 4),
                long_ma=round(long_ma, 4),
                latest_price=latest_price,
                strategy_name=strategy_name,
                message="Golden cross detected.",
            )
        if prev_short >= prev_long and short_ma < long_ma:
            return SignalResult(
                symbol=symbol,
                signal="SELL",
                short_ma=round(short_ma, 4),
                long_ma=round(long_ma, 4),
                latest_price=latest_price,
                strategy_name=strategy_name,
                message="Dead cross detected.",
            )

    direction = "above" if short_ma > long_ma else "below"
    return SignalResult(
        symbol=symbol,
        signal="HOLD",
        short_ma=round(short_ma, 4),
        long_ma=round(long_ma, 4),
        latest_price=latest_price,
        strategy_name=strategy_name,
        message=f"Short MA {direction} Long MA. No crossover.",
    )


class SignalService:
    """売買シグナル評価のビジネスロジックを集約するサービス。"""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    def evaluate(
        self,
        symbol: str,
        strategy_name: str,
        short_window: int,
        long_window: int,
        ktype: str = "K_DAY",
    ) -> SignalResult:
        """指定銘柄のローソク足を取得し、SMA クロスオーバーを評価する。"""

        # 長い方の MA 計算に必要な数 + バッファ
        count = max(short_window, long_window) + 10
        candle_result = BrokerService(self.settings).get_market_candles(
            symbol=symbol, ktype=ktype, count=count
        )
        if candle_result.status != "ok":
            return SignalResult(
                symbol=symbol,
                signal="HOLD",
                strategy_name=strategy_name,
                message=f"Candle fetch failed: {candle_result.message}",
            )

        prices = [float(r["close"]) for r in candle_result.rows if "close" in r]
        return evaluate_sma_crossover(
            symbol=symbol,
            prices=prices,
            strategy_name=strategy_name,
            short_window=short_window,
            long_window=long_window,
        )
