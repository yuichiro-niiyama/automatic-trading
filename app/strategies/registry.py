"""戦略 evaluator の登録・ルックアップ。"""

from __future__ import annotations

from typing import Optional

from app.strategies.base import EvaluatorFn
from app.strategies.ema_pullback import evaluate_ema_pullback
from app.strategies.legacy_sma import run_legacy_sma
from app.strategies.macd import evaluate_macd_v2
from app.strategies.orb_breakout import evaluate_orb_breakout
from app.strategies.rsi import evaluate_rsi_v2
from app.strategies.squeeze_breakout import evaluate_squeeze_breakout
from app.strategies.vwap_reversion import evaluate_vwap_reversion


class StrategyRegistry:
    """戦略タイプ文字列から evaluator 関数を解決するレジストリ。"""

    def __init__(self) -> None:
        self._evaluators: dict[str, EvaluatorFn] = {}

    def register(self, strategy_type: str, evaluator: EvaluatorFn) -> None:
        """戦略タイプに evaluator を登録する。

        Args:
            strategy_type: 戦略タイプ識別子。
            evaluator: OHLCV ベースの evaluator 関数。
        """
        self._evaluators[strategy_type] = evaluator

    def get(self, strategy_type: str) -> Optional[EvaluatorFn]:
        """登録済み evaluator を返す。

        Args:
            strategy_type: 戦略タイプ識別子。

        Returns:
            evaluator 関数。未登録の場合は None。
        """
        return self._evaluators.get(strategy_type)

    def as_dict(self) -> dict[str, EvaluatorFn]:
        """登録内容のコピーを返す（後方互換・診断用）。

        Returns:
            strategy_type → evaluator 関数の dict（シャローコピー）。
        """
        return dict(self._evaluators)

    @staticmethod
    def estimate_candle_count(strategy_type: str, params: dict) -> int:
        """戦略タイプとパラメータから必要なローソク足数を推定する。

        新戦略は VWAP/ORB のため当日 intraday を十分含む 200 本を既定とし、
        Squeeze は (window + lookback) に追加バッファを取る。

        Args:
            strategy_type: 戦略タイプ。
            params: 戦略固有パラメータ。

        Returns:
            必要なローソク足数。
        """
        if strategy_type == "sma_crossover":
            # トレンドフィルタ EMA50 に対応するため、最低 60 本（50 + 余裕）を確保する。
            return max(int(params.get("short_window", 5)), int(params.get("long_window", 20)), 60)
        if strategy_type == "rsi":
            return int(params.get("window", 14)) + 60  # トレンドフィルタ EMA50 + 余裕
        if strategy_type == "macd":
            return int(params.get("slow", 26)) + int(params.get("signal_period", 9)) + 60
        if strategy_type == "squeeze_breakout":
            return int(params.get("window", 20)) + int(params.get("squeeze_lookback", 20)) + 60
        if strategy_type == "ema_pullback":
            return int(params.get("slow_ema", 50)) + 60
        if strategy_type == "vwap_reversion":
            return 200  # 当日 intraday を十分含む本数
        if strategy_type == "orb_breakout":
            return 200
        if strategy_type == "bollinger":
            return int(params.get("window", 20)) + 30
        return 100


def create_default_registry() -> StrategyRegistry:
    """既定の戦略 evaluator を登録したレジストリを返す。

    Returns:
        rsi / macd / squeeze_breakout 等が登録済みの StrategyRegistry。
    """
    registry = StrategyRegistry()
    # 現行戦略 evaluator を登録（sma_crossover は後方互換のため残す）
    registry.register("rsi", evaluate_rsi_v2)
    registry.register("macd", evaluate_macd_v2)
    registry.register("squeeze_breakout", evaluate_squeeze_breakout)
    registry.register("ema_pullback", evaluate_ema_pullback)
    registry.register("vwap_reversion", evaluate_vwap_reversion)
    registry.register("orb_breakout", evaluate_orb_breakout)
    registry.register("sma_crossover", run_legacy_sma)  # 後方互換のため残す（バックテスト等から参照）
    # 旧 bollinger は squeeze_breakout で置換するが、入力 type が来た場合はフォールバック。
    registry.register("bollinger", evaluate_squeeze_breakout)
    return registry


DEFAULT_REGISTRY = create_default_registry()
