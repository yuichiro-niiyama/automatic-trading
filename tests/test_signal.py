from app.schemas.signal import SignalResult
from app.services.signal_service import compute_sma, evaluate_sma_crossover


def test_compute_sma() -> None:
    prices = [10.0, 12.0, 14.0, 16.0, 18.0]
    assert compute_sma(prices, 3) == 16.0  # (14+16+18)/3
    assert compute_sma(prices, 5) == 14.0  # (10+12+14+16+18)/5
    assert compute_sma(prices, 10) is None
    assert compute_sma([], 5) is None
    assert compute_sma(prices, 0) is None
    assert compute_sma(prices, -1) is None


def test_evaluate_golden_cross() -> None:
    """Build prices where short MA crosses above long MA at the final candle."""
    prices = [10.0] * 9 + [9.0] * 5  # short=9.0, long=9.5 (short < long)
    prices.append(15.0)  # short=10.2, long=10.0 (short > long, cross from below)
    result = evaluate_sma_crossover("US.AAPL", prices, "test", 5, 10)
    assert result.signal == "BUY"
    assert result.short_ma == 10.2
    assert result.long_ma == 10.0
    assert "Golden cross" in result.message


def test_evaluate_dead_cross() -> None:
    """Build prices where short MA crosses below long MA at the final candle."""
    prices = [10.0] * 9 + [11.0] * 5  # short=11.0, long=10.5 (short > long)
    prices.append(5.0)  # short=9.8, long=10.0 (short < long, cross from above)
    result = evaluate_sma_crossover("US.AAPL", prices, "test", 5, 10)
    assert result.signal == "SELL"
    assert "Dead cross" in result.message


def test_evaluate_hold() -> None:
    """Prices trending up with no crossover at final candle."""
    prices = [float(i) for i in range(100, 130)]  # steady uptrend
    result = evaluate_sma_crossover("US.AAPL", prices, "test", 5, 20)
    assert result.signal == "HOLD"


def test_evaluate_insufficient_data() -> None:
    result = evaluate_sma_crossover("US.AAPL", [10.0] * 8, "test", 5, 20)
    assert result.signal == "HOLD"
    assert "Insufficient data" in result.message


def test_signal_result_model() -> None:
    sr = SignalResult(
        symbol="US.AAPL",
        signal="BUY",
        short_ma=150.0,
        long_ma=148.5,
        latest_price=151.0,
        strategy_name="test",
        message="Golden cross detected.",
    )
    assert sr.signal == "BUY"
    assert sr.latest_price == 151.0
