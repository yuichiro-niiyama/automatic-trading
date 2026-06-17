"""売買シグナル評価サービス。

SignalService はローソク足取得・戦略ディスパッチ・共通フィルタ・
同銘柄集約を担当する。個別戦略の evaluator は app.strategies に委譲する。
"""

from __future__ import annotations

import abc
from typing import TYPE_CHECKING, Optional

from app.core.config import Settings
from app.factories.broker_factory import BrokerFactory
from app.interfaces.broker_gateway import BrokerGateway
from app.schemas.signal import SignalConfidence, SignalResult
from app.services.broker.service import BrokerService
from app.clients.moomoo_client import MoomooClient
from app.services.trading.order_sizing import ORDER_SIZING_PARAM_KEYS
from app.strategies import (
    COMMON_FILTER_PARAM_KEYS,
    DEFAULT_REGISTRY,
    apply_common_filters,
    compute_atr,
    compute_ema,
    compute_sma,
    evaluate_ema_pullback,
    evaluate_macd_v2,
    evaluate_orb_breakout,
    evaluate_rsi_v2,
    evaluate_sma_crossover,
    evaluate_squeeze_breakout,
    evaluate_vwap_reversion,
    extract,
    passes_atr_filter,
    passes_trend_filter,
    passes_volume_filter,
)
from app.strategies.registry import StrategyRegistry

if TYPE_CHECKING:
    from app.domain.trading_profile import TradingProfile

# 後方互換: テスト・スクリプトが参照するプライベート名
_COMMON_FILTER_PARAM_KEYS = COMMON_FILTER_PARAM_KEYS
_STRATEGY_EVALUATORS = DEFAULT_REGISTRY.as_dict()
_apply_common_filters = apply_common_filters
_extract = extract
_passes_volume_filter = passes_volume_filter
_passes_atr_filter = passes_atr_filter
_passes_trend_filter = passes_trend_filter
_estimate_candle_count = StrategyRegistry.estimate_candle_count


# ---------------------------------------------------------------------------
# 二次判定インターフェース（AI 拡張ポイント）
# ---------------------------------------------------------------------------


class SecondaryJudge(abc.ABC):
    """シグナル二次判定の抽象インターフェース。

    Phase6 で AI 判定を差し替え可能にするための境界。
    実装クラスは `judge()` で一次判定に信頼度スコアと推論根拠を付与する。
    """

    @abc.abstractmethod
    def judge(self, primary: SignalResult) -> SignalConfidence:
        """一次判定を受け取り、信頼度を付与した SignalConfidence を返す。"""
        ...

    @property
    @abc.abstractmethod
    def available(self) -> bool:
        """この二次判定機構が利用可能かを返す。"""
        ...


class PassThroughJudge(SecondaryJudge):
    """AI 未実装時のパススルー二次判定。"""

    def judge(self, primary: SignalResult) -> SignalConfidence:
        data = primary.model_dump()
        return SignalConfidence(
            **data,
            confidence_score=primary.score,
            ai_reasoning=None,
            ai_available=False,
        )

    @property
    def available(self) -> bool:
        return False


# ---------------------------------------------------------------------------
# SignalService
# ---------------------------------------------------------------------------


class SignalService:
    """売買シグナル評価のビジネスロジックを集約するサービス。"""

    def __init__(
        self,
        settings: Settings,
        profile: Optional[TradingProfile] = None,
        registry: Optional[StrategyRegistry] = None,
    ) -> None:
        """SignalService を初期化する。

        Args:
            settings: アプリケーション設定。
            profile: 共有 BrokerGateway 用の TradingProfile。省略時は Factory 経由。
            registry: 戦略 evaluator レジストリ。省略時は DEFAULT_REGISTRY。
        """
        self.settings = settings
        self._profile = profile
        self._secondary_judge: SecondaryJudge = PassThroughJudge()
        self._registry = registry or DEFAULT_REGISTRY

    def _make_broker(self) -> BrokerGateway:
        """BrokerGateway を生成する。"""
        if self._profile is not None:
            client = MoomooClient(self.settings.moomoo_opend_host, self.settings.moomoo_opend_port)
            return BrokerService(client, self._profile)
        return BrokerFactory.create(self.settings)

    def set_secondary_judge(self, judge: SecondaryJudge) -> None:
        """AI 二次判定の実装を差し替える（Phase6 で AI 組み込み時に使用）。"""
        self._secondary_judge = judge

    def evaluate(
        self,
        symbol: str,
        strategy_name: str,
        short_window: int,
        long_window: int,
        ktype: str = "K_DAY",
    ) -> SignalResult:
        """SMA クロスオーバーを単発評価する（後方互換 API）。

        Args:
            symbol: 銘柄コード。
            strategy_name: 戦略の表示名。
            short_window: 短期 MA の期間。
            long_window: 長期 MA の期間。
            ktype: ローソク足種別。

        Returns:
            シグナル判定結果。
        """
        return self._run_primary(
            symbol, strategy_name, "sma_crossover",
            {"short_window": short_window, "long_window": long_window}, ktype,
        )

    def evaluate_batch(self, requests: list[dict]) -> list[SignalResult]:
        """複数銘柄×戦略のシグナルを単一の OpenQuoteContext で一括評価する。

        - 重複ローソク足リクエストはまとめて 1 度だけ取得する。
        - 各 evaluator 結果に共通フィルタ（出来高 / ATR / トレンド）を適用する。
        - 同一銘柄で複数戦略のシグナルが立った場合は信頼度スコアで集約する
          （対立シグナルは保守的に HOLD）。

        Args:
            requests: 各要素は {"symbol", "strategy_name", "strategy_type",
                "ktype", **params} を含む辞書。

        Returns:
            銘柄ごとに集約された結果を、入力順序でリクエスト数だけ並べたリスト。
            集約により同銘柄の他リクエストは HOLD として返す。
        """
        candle_specs: dict[tuple[str, str, int], int] = {}
        candle_requests: list[tuple[str, str, int]] = []
        eval_targets: list[dict] = []

        for req in requests:
            symbol = str(req["symbol"])
            ktype = str(req.get("ktype", "K_DAY"))
            strategy_type = str(req.get("strategy_type", "sma_crossover"))
            strategy_name = str(req["strategy_name"])
            count = StrategyRegistry.estimate_candle_count(strategy_type, req)
            key = (symbol, ktype, count)
            if key not in candle_specs:
                candle_specs[key] = len(candle_requests)
                candle_requests.append((symbol, ktype, count))
            eval_targets.append({
                "candle_idx": candle_specs[key],
                "symbol": symbol,
                "strategy_type": strategy_type,
                "strategy_name": strategy_name,
                "params": {k: v for k, v in req.items()
                           if k not in ("symbol", "strategy_name", "strategy_type", "ktype")},
            })

        candle_results = self._make_broker().get_market_candles_batch(candle_requests)

        per_strategy: list[SignalResult] = []
        for tgt in eval_targets:
            cr = candle_results[tgt["candle_idx"]] if tgt["candle_idx"] < len(candle_results) else None
            if cr is None or cr.status != "ok":
                per_strategy.append(SignalResult(
                    symbol=tgt["symbol"], signal="HOLD",
                    strategy_name=tgt["strategy_name"],
                    message=f"Candle fetch failed: {cr.message if cr else 'no result'}",
                ))
                continue
            evaluator = self._registry.get(tgt["strategy_type"])
            if evaluator is None:
                per_strategy.append(SignalResult(
                    symbol=tgt["symbol"], signal="HOLD",
                    strategy_name=tgt["strategy_name"],
                    message=f"Unknown strategy type: {tgt['strategy_type']}",
                ))
                continue
            # フィルタ専用パラメータは evaluator の引数ではないため、ここで除外する。
            evaluator_params = {
                k: v for k, v in tgt["params"].items()
                if k not in COMMON_FILTER_PARAM_KEYS and k not in ORDER_SIZING_PARAM_KEYS and k != "ktype"
            }
            try:
                primary = evaluator(
                    symbol=cr.symbol,
                    candles=cr.rows,
                    strategy_name=tgt["strategy_name"],
                    **evaluator_params,
                )
            except TypeError:
                # 旧シグネチャ evaluator（prices）への自動フォールバック。
                closes = extract(cr.rows, "close")
                primary = evaluator(
                    symbol=cr.symbol,
                    prices=closes,
                    strategy_name=tgt["strategy_name"],
                    **evaluator_params,
                )
            primary = apply_common_filters(primary, cr.rows, params=tgt["params"])
            per_strategy.append(primary)

        return self.aggregate_by_symbol(eval_targets, per_strategy)

    @staticmethod
    def aggregate_by_symbol(
        targets: list[dict],
        results: list[SignalResult],
    ) -> list[SignalResult]:
        """同銘柄で出た複数シグナルを 1 本に集約し、targets 順に並べ直す。

        集約ルール:
        - BUY と SELL の対立があれば全て HOLD（保守的）。
        - 同方向のみであれば最高 score の 1 本を採用し、他は HOLD で返す。

        Args:
            targets: evaluate_batch 内の eval_targets。
            results: 各 target に対応する一次判定結果。

        Returns:
            targets と同順の最終結果。
        """
        per_symbol_buy: dict[str, tuple[int, SignalResult]] = {}
        per_symbol_sell: dict[str, tuple[int, SignalResult]] = {}
        for i, (tgt, res) in enumerate(zip(targets, results)):
            sym = tgt["symbol"]
            if res.signal == "BUY":
                cur = per_symbol_buy.get(sym)
                if cur is None or (res.score or 0.0) > (cur[1].score or 0.0):
                    per_symbol_buy[sym] = (i, res)
            elif res.signal == "SELL":
                cur = per_symbol_sell.get(sym)
                if cur is None or (res.score or 0.0) > (cur[1].score or 0.0):
                    per_symbol_sell[sym] = (i, res)

        # 対立がある銘柄は全 HOLD に倒す。
        conflict = set(per_symbol_buy.keys()) & set(per_symbol_sell.keys())

        finalized: list[SignalResult] = []
        for i, (tgt, res) in enumerate(zip(targets, results)):
            sym = tgt["symbol"]
            if sym in conflict and res.signal in ("BUY", "SELL"):
                finalized.append(res.model_copy(update={
                    "signal": "HOLD",
                    "score": 0.0,
                    "message": f"{res.message} | Suppressed: conflicting signals on {sym}.",
                }))
                continue
            if res.signal == "BUY":
                winner = per_symbol_buy.get(sym)
                if winner is None or winner[0] != i:
                    finalized.append(res.model_copy(update={
                        "signal": "HOLD",
                        "message": f"{res.message} | Skipped: lower score than peer.",
                    }))
                    continue
            elif res.signal == "SELL":
                winner = per_symbol_sell.get(sym)
                if winner is None or winner[0] != i:
                    finalized.append(res.model_copy(update={
                        "signal": "HOLD",
                        "message": f"{res.message} | Skipped: lower score than peer.",
                    }))
                    continue
            finalized.append(res)
        return finalized

    def evaluate_with_confidence(
        self,
        symbol: str,
        strategy_name: str,
        short_window: int,
        long_window: int,
        ktype: str = "K_DAY",
    ) -> SignalConfidence:
        """一次判定 → 二次判定のパイプラインを実行し、信頼度スコア付きで返す。

        Args:
            symbol: 銘柄コード。
            strategy_name: 戦略の表示名。
            short_window: 短期 MA の期間。
            long_window: 長期 MA の期間。
            ktype: ローソク足種別。

        Returns:
            信頼度スコアと AI 推論を含む SignalConfidence。
        """
        primary = self._run_primary(
            symbol, strategy_name, "sma_crossover",
            {"short_window": short_window, "long_window": long_window}, ktype,
        )
        return self._secondary_judge.judge(primary)

    @staticmethod
    def no_strategy_result(symbol: str) -> SignalConfidence:
        """有効な戦略が見つからない場合の結果を返す。"""
        primary = SignalResult(
            symbol=symbol,
            signal="HOLD",
            strategy_name="none",
            message="No enabled strategy found.",
        )
        return PassThroughJudge().judge(primary)

    # ------------------------------------------------------------------
    # private helpers
    # ------------------------------------------------------------------

    def _run_primary(
        self,
        symbol: str,
        strategy_name: str,
        strategy_type: str,
        params: dict,
        ktype: str = "K_DAY",
    ) -> SignalResult:
        """戦略タイプに応じた一次判定を実行する（単発用）。

        Args:
            symbol: 銘柄コード。
            strategy_name: 戦略の表示名。
            strategy_type: 戦略タイプ。
            params: 戦略パラメータ。
            ktype: ローソク足種別。

        Returns:
            シグナル判定結果。
        """
        evaluator = self._registry.get(strategy_type)
        if evaluator is None:
            return SignalResult(
                symbol=symbol, signal="HOLD", strategy_name=strategy_name,
                message=f"Unknown strategy type: {strategy_type}",
            )

        count = StrategyRegistry.estimate_candle_count(strategy_type, params)
        candle_result = self._make_broker().get_market_candles(
            symbol=symbol, ktype=ktype, count=count,
        )
        if candle_result.status != "ok":
            return SignalResult(
                symbol=symbol, signal="HOLD", strategy_name=strategy_name,
                message=f"Candle fetch failed: {candle_result.message}",
            )

        evaluator_params = {
            k: v for k, v in params.items()
            if k not in COMMON_FILTER_PARAM_KEYS and k not in ORDER_SIZING_PARAM_KEYS and k != "ktype"
        }
        try:
            primary = evaluator(
                symbol=symbol,
                candles=candle_result.rows,
                strategy_name=strategy_name,
                **evaluator_params,
            )
        except TypeError:
            closes = extract(candle_result.rows, "close")
            primary = evaluator(
                symbol=symbol,
                prices=closes,
                strategy_name=strategy_name,
                **evaluator_params,
            )
        return apply_common_filters(primary, candle_result.rows, params=params)
