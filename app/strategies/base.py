"""戦略 evaluator の型定義。"""

from __future__ import annotations

import abc
from typing import Any, Callable, Protocol, runtime_checkable

from app.schemas.signal import SignalResult

EvaluatorFn = Callable[..., SignalResult]


@runtime_checkable
class StrategyEvaluator(Protocol):
    """OHLCV ローソク足を受け取り SignalResult を返す戦略 evaluator。"""

    def __call__(
        self,
        symbol: str,
        candles: list[dict],
        strategy_name: str,
        **params: Any,
    ) -> SignalResult:
        """OHLCV ローソク足からシグナルを評価する。

        Args:
            symbol: 銘柄コード。
            candles: ローソク足データ（time_key / open / high / low / close / volume）。
            strategy_name: 戦略の表示名。
            **params: 戦略固有パラメータ（window 等）。

        Returns:
            シグナル判定結果。
        """
        ...


class StrategyEvaluatorABC(abc.ABC):
    """クラスベースの戦略 evaluator 用抽象基底。"""

    @abc.abstractmethod
    def evaluate(
        self,
        symbol: str,
        candles: list[dict],
        strategy_name: str,
        **params: Any,
    ) -> SignalResult:
        """OHLCV ローソク足からシグナルを評価する。

        Args:
            symbol: 銘柄コード。
            candles: ローソク足データ。
            strategy_name: 戦略の表示名。
            **params: 戦略固有パラメータ。

        Returns:
            シグナル判定結果。
        """
        ...
