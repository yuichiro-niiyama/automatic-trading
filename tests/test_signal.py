from typing import Optional

from app.schemas.signal import SignalConfidence, SignalResult
from app.services.signal_service import (
    PassThroughJudge,
    SignalService,
    _apply_common_filters,
    compute_sma,
    evaluate_ema_pullback,
    evaluate_macd_v2,
    evaluate_orb_breakout,
    evaluate_rsi_v2,
    evaluate_sma_crossover,
    evaluate_squeeze_breakout,
    evaluate_vwap_reversion,
)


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


# ------------------------------------------------------------------
# 新戦略（OHLCV ベース）の動作テスト
# ------------------------------------------------------------------


def _mk(close: float, high: Optional[float] = None, low: Optional[float] = None,
        vol: float = 1000.0, ts: str = "2026-05-08 09:30:00") -> dict:
    """テスト用ローソク足を生成する。"""
    return {
        "close": close,
        "high": high if high is not None else close * 1.005,
        "low": low if low is not None else close * 0.995,
        "open": close,
        "volume": vol,
        "time_key": ts,
    }


def test_rsi_v2_oversold_triggers_buy() -> None:
    prices = [100.0]
    for _ in range(30):
        prices.append(prices[-1] * 0.99)
    candles = [_mk(p, ts=f"2026-05-08 09:{30 + i:02d}:00") for i, p in enumerate(prices)]
    r = evaluate_rsi_v2("US.X", candles, "rsi", window=14, oversold=25, overbought=75)
    assert r.signal == "BUY"
    assert r.score is not None and r.score > 0.4
    assert r.rsi_value is not None


def test_rsi_v2_neutral_returns_hold() -> None:
    prices = [100.0 + (i % 3) * 0.1 for i in range(40)]
    candles = [_mk(p) for p in prices]
    r = evaluate_rsi_v2("US.X", candles, "rsi")
    assert r.signal == "HOLD"


def test_macd_v2_requires_zero_line_and_expansion() -> None:
    """単純クロスのみではダマシで HOLD（ゼロライン上 + ヒスト拡大が必要）。"""
    prices = [100.0 - i * 0.01 for i in range(40)]  # ほぼフラット
    candles = [_mk(p) for p in prices]
    r = evaluate_macd_v2("US.X", candles, "macd")
    assert r.signal == "HOLD"


def test_squeeze_breakout_skips_when_no_squeeze() -> None:
    prices = [100.0 + (i % 5) * 2.0 for i in range(120)]  # 大きく振動 → squeeze 不成立
    candles = [_mk(p) for p in prices]
    r = evaluate_squeeze_breakout("US.X", candles, "squeeze")
    assert r.signal == "HOLD"


def test_ema_pullback_buy_in_uptrend() -> None:
    prices = [100.0 + i * 0.5 for i in range(60)]
    prices.append(prices[-1] * 0.997)  # わずかに押し戻し
    candles = [_mk(p) for p in prices]
    r = evaluate_ema_pullback("US.X", candles, "ema", pullback_pct=5.0)
    assert r.signal in ("BUY", "HOLD")


def test_vwap_reversion_buy_on_downside_deviation() -> None:
    prices = [100.0] * 30 + [93.0]
    candles = [_mk(p, vol=1000, ts=f"2026-05-08 09:{30 + i // 5:02d}:{(i % 5) * 10:02d}")
               for i, p in enumerate(prices)]
    r = evaluate_vwap_reversion("US.X", candles, "vwap", deviation_sigma=1.0)
    assert r.signal == "BUY"
    assert r.vwap_value is not None


def test_orb_breakout_above_opening_range() -> None:
    bars = [_mk(100.0, high=101.0, low=99.0,
                ts=f"2026-05-08 09:{30 + i * 5:02d}:00") for i in range(6)]
    bars.append(_mk(102.0, high=102.5, low=101.5, ts="2026-05-08 10:00:00"))
    r = evaluate_orb_breakout("US.X", bars, "orb")
    assert r.signal == "BUY"
    assert r.orb_high == 101.0
    assert r.orb_low == 99.0


def test_orb_breakout_inside_range_holds() -> None:
    bars = [_mk(100.0, high=101.0, low=99.0,
                ts=f"2026-05-08 09:{30 + i * 5:02d}:00") for i in range(6)]
    bars.append(_mk(100.2, high=100.5, low=99.8, ts="2026-05-08 10:00:00"))
    r = evaluate_orb_breakout("US.X", bars, "orb")
    assert r.signal == "HOLD"


def test_common_filter_rejects_low_volume() -> None:
    """出来高が平均の 1.5 倍未満なら BUY を HOLD に降格させる。

    最新完了済み足（[-2]）が低出来高の場合にフィルタが発動する。
    volumes[-1] は現在進行中の未完了足のため判定対象から除外される。
    """
    candles = [_mk(100.0 + i * 0.1, vol=1000) for i in range(30)]
    # 最新完了済み足（[-2]）を薄商いに設定する
    candles[-2] = _mk(102.9, vol=500)  # 直近完了足が薄商い
    primary = SignalResult(
        symbol="US.X", signal="BUY", strategy_name="test",
        score=0.8, message="raw buy",
    )
    params = {"volume_multiplier": 1.0, "trend_window": 0, "max_atr_pct": 0}
    out = _apply_common_filters(primary, candles, params)
    assert out.signal == "HOLD"
    assert "low volume" in out.message


def test_aggregate_by_symbol_picks_highest_score() -> None:
    targets = [
        {"symbol": "US.X", "strategy_type": "rsi", "strategy_name": "a"},
        {"symbol": "US.X", "strategy_type": "vwap_reversion", "strategy_name": "b"},
    ]
    results = [
        SignalResult(symbol="US.X", signal="BUY", score=0.5, strategy_name="a", message=""),
        SignalResult(symbol="US.X", signal="BUY", score=0.8, strategy_name="b", message=""),
    ]
    agg = SignalService.aggregate_by_symbol(targets, results)
    # 高スコア b が採用、a は HOLD に降格。
    assert agg[0].signal == "HOLD"
    assert agg[1].signal == "BUY"
    assert agg[1].score == 0.8


def test_aggregate_by_symbol_suppresses_conflict() -> None:
    targets = [
        {"symbol": "US.X", "strategy_name": "a"},
        {"symbol": "US.X", "strategy_name": "b"},
    ]
    results = [
        SignalResult(symbol="US.X", signal="BUY", score=0.7, strategy_name="a", message=""),
        SignalResult(symbol="US.X", signal="SELL", score=0.7, strategy_name="b", message=""),
    ]
    agg = SignalService.aggregate_by_symbol(targets, results)
    assert agg[0].signal == "HOLD"
    assert agg[1].signal == "HOLD"
    assert "conflicting" in agg[0].message
