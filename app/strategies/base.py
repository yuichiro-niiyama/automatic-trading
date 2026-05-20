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
        """シグナルを評価する。"""
        ...
