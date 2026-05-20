"""戦略 evaluator パッケージ。"""

from app.strategies.base import EvaluatorFn, StrategyEvaluator, StrategyEvaluatorABC
from app.strategies.ema_pullback import evaluate_ema_pullback
from app.strategies.filters import (
    COMMON_FILTER_PARAM_KEYS,
    apply_common_filters,
    extract,
    last_close,
    passes_atr_filter,
    passes_trend_filter,
    passes_volume_filter,
    today_intraday_candles,
)
from app.strategies.indicators import (
    compute_atr,
    compute_bollinger,
    compute_ema,
    compute_macd,
    compute_rsi,
    compute_sma,
)
from app.strategies.legacy_sma import evaluate_sma_crossover, run_legacy_sma
from app.strategies.macd import evaluate_macd_v2
from app.strategies.orb_breakout import evaluate_orb_breakout
from app.strategies.registry import DEFAULT_REGISTRY, StrategyRegistry, create_default_registry
from app.strategies.rsi import evaluate_rsi_v2
from app.strategies.squeeze_breakout import evaluate_squeeze_breakout
from app.strategies.vwap_reversion import evaluate_vwap_reversion

__all__ = [
    "COMMON_FILTER_PARAM_KEYS",
    "DEFAULT_REGISTRY",
    "EvaluatorFn",
    "StrategyEvaluator",
    "StrategyEvaluatorABC",
    "StrategyRegistry",
    "apply_common_filters",
    "compute_atr",
    "compute_bollinger",
    "compute_ema",
    "compute_macd",
    "compute_rsi",
    "compute_sma",
    "create_default_registry",
    "evaluate_ema_pullback",
    "evaluate_macd_v2",
    "evaluate_orb_breakout",
    "evaluate_rsi_v2",
    "evaluate_sma_crossover",
    "evaluate_squeeze_breakout",
    "evaluate_vwap_reversion",
    "extract",
    "last_close",
    "passes_atr_filter",
    "passes_trend_filter",
    "passes_volume_filter",
    "run_legacy_sma",
    "today_intraday_candles",
]
