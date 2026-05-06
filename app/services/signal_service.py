import abc

from app.core.config import Settings
from app.schemas.signal import SignalConfidence, SignalResult
from app.services.broker_service import BrokerService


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
    """AI 未実装時のパススルー二次判定。

    一次判定をそのまま通し、信頼度・推論は null にする。
    """

    def judge(self, primary: SignalResult) -> SignalConfidence:
        return SignalConfidence(
            **primary.model_dump(),
            confidence_score=None,
            ai_reasoning=None,
            ai_available=False,
        )

    @property
    def available(self) -> bool:
        return False


def compute_sma(prices: list[float], window: int) -> float | None:
    """末尾 window 件の単純移動平均を計算する。

    Args:
        prices: 時系列価格リスト（末尾が最新）。
        window: 移動平均の期間。

    Returns:
        移動平均値。データ不足または window <= 0 の場合は None。
    """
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

    Args:
        symbol: 銘柄コード。
        prices: 時系列価格リスト（末尾が最新）。
        strategy_name: 使用する戦略の表示名。
        short_window: 短期移動平均の期間。
        long_window: 長期移動平均の期間。

    Returns:
        シグナル判定結果を含む SignalResult。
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
        self._secondary_judge: SecondaryJudge = PassThroughJudge()

    def set_secondary_judge(self, judge: SecondaryJudge) -> None:
        """AI 二次判定の実装を差し替える。Phase6 で AI 組み込み時に使用。"""
        self._secondary_judge = judge

    def evaluate(
        self,
        symbol: str,
        strategy_name: str,
        short_window: int,
        long_window: int,
        ktype: str = "K_DAY",
    ) -> SignalResult:
        """BrokerService からローソク足を取得し、SMA クロスオーバーを評価する。

        Args:
            symbol: 銘柄コード。
            strategy_name: 戦略の表示名。
            short_window: 短期 MA の期間。
            long_window: 長期 MA の期間。
            ktype: ローソク足種別（デフォルト K_DAY）。

        Returns:
            シグナル判定結果を含む SignalResult。
        """
        return self._run_primary(symbol, strategy_name, short_window, long_window, ktype)

    def evaluate_batch(
        self,
        requests: list[dict],
    ) -> list[SignalResult]:
        """複数銘柄のシグナルを単一の OpenQuoteContext で一括評価する。

        Args:
            requests: 各要素は {"symbol", "strategy_name", "short_window",
                      "long_window", "ktype"} を含む辞書。

        Returns:
            各リクエストに対応する SignalResult のリスト（順序保持）。
        """
        # (symbol, ktype, count) ごとに一意な candle リクエストを収集
        candle_specs: dict[tuple[str, str, int], int] = {}  # key -> index in candle list
        candle_requests: list[tuple[str, str, int]] = []
        eval_indices: list[tuple[int, str, int, int]] = []  # (candle_idx, strategy_name, short, long)

        for req in requests:
            symbol = str(req["symbol"])
            ktype = str(req.get("ktype", "K_DAY"))
            short_window = int(req["short_window"])
            long_window = int(req["long_window"])
            strategy_name = str(req["strategy_name"])
            count = max(short_window, long_window) + 10
            key = (symbol, ktype, count)
            if key not in candle_specs:
                candle_specs[key] = len(candle_requests)
                candle_requests.append((symbol, ktype, count))
            eval_indices.append((candle_specs[key], strategy_name, short_window, long_window))

        # 一括でローソク足取得
        candle_results = BrokerService(self.settings).get_market_candles_batch(candle_requests)

        # 各評価を実行
        results: list[SignalResult] = []
        for candle_idx, strategy_name, short_window, long_window in eval_indices:
            cr = candle_results[candle_idx] if candle_idx < len(candle_results) else None
            if cr is None or cr.status != "ok":
                results.append(SignalResult(
                    symbol=candle_requests[candle_idx][0] if cr else "unknown",
                    signal="HOLD",
                    strategy_name=strategy_name,
                    message=f"Candle fetch failed: {cr.message if cr else 'no result'}",
                ))
                continue
            prices = [float(r["close"]) for r in cr.rows if "close" in r]
            results.append(evaluate_sma_crossover(
                symbol=cr.symbol,
                prices=prices,
                strategy_name=strategy_name,
                short_window=short_window,
                long_window=long_window,
            ))
        return results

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
            ktype: ローソク足種別（デフォルト K_DAY）。

        Returns:
            信頼度スコアとAI推論を含む SignalConfidence。
        """
        primary = self._run_primary(symbol, strategy_name, short_window, long_window, ktype)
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
        short_window: int,
        long_window: int,
        ktype: str = "K_DAY",
    ) -> SignalResult:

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
