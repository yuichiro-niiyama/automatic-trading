from app.schemas.signal import SignalConfidence, SignalResult
from app.services.signal_service import PassThroughJudge, compute_sma, evaluate_sma_crossover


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


# ------------------------------------------------------------------
# Phase 6-1: SecondaryJudge / SignalConfidence
# ------------------------------------------------------------------


def test_pass_through_judge() -> None:
    """PassThroughJudge は一次判定をそのまま通し、AI フィールドは null にする。"""
    primary = SignalResult(
        symbol="US.AAPL",
        signal="BUY",
        short_ma=150.0,
        long_ma=148.5,
        latest_price=151.0,
        strategy_name="test",
        message="Golden cross detected.",
    )
    judge = PassThroughJudge()
    result = judge.judge(primary)

    assert result.signal == "BUY"
    assert result.symbol == "US.AAPL"
    assert result.short_ma == 150.0
    assert result.latest_price == 151.0
    assert result.confidence_score is None
    assert result.ai_reasoning is None
    assert result.ai_available is False
    assert judge.available is False


def test_pass_through_judge_hold() -> None:
    """PassThroughJudge は HOLD 判定もそのまま通す。"""
    primary = SignalResult(
        symbol="US.MSFT",
        signal="HOLD",
        strategy_name="test",
        message="No crossover.",
    )
    result = PassThroughJudge().judge(primary)
    assert result.signal == "HOLD"
    assert result.confidence_score is None
    assert result.ai_available is False


def test_signal_confidence_model() -> None:
    """SignalConfidence モデルが全フィールドを持つ。"""
    sc = SignalConfidence(
        symbol="US.TSLA",
        signal="SELL",
        short_ma=200.0,
        long_ma=210.0,
        latest_price=195.0,
        strategy_name="test",
        message="Dead cross detected.",
        confidence_score=0.85,
        ai_reasoning="RSI also indicates oversold, confirming the signal.",
        ai_available=True,
    )
    assert sc.confidence_score == 0.85
    assert sc.ai_available is True
    assert "RSI" in sc.ai_reasoning or sc.ai_reasoning is not None

    # 未実装時は null
    sc_null = SignalConfidence(
        symbol="US.AAPL",
        signal="BUY",
        strategy_name="test",
        message="ok",
        confidence_score=None,
        ai_reasoning=None,
        ai_available=False,
    )
    assert sc_null.confidence_score is None
    assert sc_null.ai_available is False
