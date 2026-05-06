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


def compute_ema(prices: list[float], window: int) -> float | None:
    """指数移動平均（EMA）を計算する。

    Args:
        prices: 時系列価格リスト（末尾が最新）。
        window: EMA の期間。

    Returns:
        EMA値。データ不足の場合は None。
    """
    if len(prices) < window or window <= 0:
        return None
    multiplier = 2.0 / (window + 1)
    ema = sum(prices[:window]) / window  # 初期値はSMA
    for price in prices[window:]:
        ema = (price - ema) * multiplier + ema
    return ema


def compute_rsi(prices: list[float], window: int = 14) -> float | None:
    """Relative Strength Index を計算する。

    Args:
        prices: 時系列価格リスト（末尾が最新）。
        window: RSI の期間（デフォルト14）。

    Returns:
        RSI値（0-100）。データ不足の場合は None。
    """
    if len(prices) < window + 1:
        return None
    gains, losses = 0.0, 0.0
    for i in range(-window, 0):
        diff = prices[i] - prices[i - 1]
        if diff > 0:
            gains += diff
        else:
            losses += -diff
    avg_gain = gains / window
    avg_loss = losses / window
    if avg_loss == 0:
        return 100.0
    rs = avg_gain / avg_loss
    return 100.0 - (100.0 / (1.0 + rs))


def compute_bollinger(prices: list[float], window: int = 20, num_std: float = 2.0) -> tuple[float, float, float] | None:
    """ボリンジャーバンドを計算する。

    Args:
        prices: 時系列価格リスト（末尾が最新）。
        window: 移動平均の期間（デフォルト20）。
        num_std: 標準偏差の倍率（デフォルト2.0）。

    Returns:
        (upper, middle, lower) のタプル。データ不足の場合は None。
    """
    if len(prices) < window:
        return None
    middle = sum(prices[-window:]) / window
    variance = sum((p - middle) ** 2 for p in prices[-window:]) / window
    std = variance ** 0.5
    return (middle + num_std * std, middle, middle - num_std * std)


def compute_macd(prices: list[float], fast: int = 12, slow: int = 26, signal_period: int = 9) -> tuple[float, float, float] | None:
    """MACDを計算する。

    Args:
        prices: 時系列価格リスト（末尾が最新）。
        fast: 短期EMAの期間（デフォルト12）。
        slow: 長期EMAの期間（デフォルト26）。
        signal_period: シグナル線の期間（デフォルト9）。

    Returns:
        (macd_line, signal_line, histogram) のタプル。データ不足の場合は None。
    """
    # MACDの計算には全期間のEMA値が必要なので、EMA値のリストを作る
    if len(prices) < slow + signal_period:
        return None
    # 簡易計算: 直近のslow+signal_period件で計算
    subset = prices[-(slow + signal_period):]
    multiplier_fast = 2.0 / (fast + 1)
    multiplier_slow = 2.0 / (slow + 1)
    multiplier_sig = 2.0 / (signal_period + 1)

    ema_fast = sum(subset[:fast]) / fast
    ema_slow = sum(subset[:slow]) / slow
    macd_values: list[float] = []
    for i in range(max(fast, slow), len(subset)):
        ema_fast = (subset[i] - ema_fast) * multiplier_fast + ema_fast
        ema_slow = (subset[i] - ema_slow) * multiplier_slow + ema_slow
        macd_values.append(ema_fast - ema_slow)

    if len(macd_values) < signal_period:
        return None
    macd_line = macd_values[-1]
    signal_line = sum(macd_values[-signal_period:]) / signal_period
    # 厳密なシグナル線EMA
    ema_signal = sum(macd_values[:signal_period]) / signal_period
    for v in macd_values[signal_period:]:
        ema_signal = (v - ema_signal) * multiplier_sig + ema_signal
    histogram = macd_line - ema_signal
    return (macd_line, ema_signal, histogram)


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


def evaluate_rsi(
    symbol: str,
    prices: list[float],
    strategy_name: str,
    window: int = 14,
    oversold: int = 30,
    overbought: int = 70,
) -> SignalResult:
    """RSI を判定し、売られすぎ→BUY、買われすぎ→SELL を返す。

    Args:
        symbol: 銘柄コード。
        prices: 時系列価格リスト（末尾が最新）。
        strategy_name: 戦略名。
        window: RSI期間（デフォルト14）。
        oversold: 売られすぎ閾値（デフォルト30）。
        overbought: 買われすぎ閾値（デフォルト70）。

    Returns:
        SignalResult。
    """
    latest_price = prices[-1] if prices else None
    rsi = compute_rsi(prices, window)
    if rsi is None:
        return SignalResult(symbol=symbol, signal="HOLD", latest_price=latest_price,
                            strategy_name=strategy_name, message=f"Insufficient data: need {window + 1} candles.")
    if rsi <= oversold:
        return SignalResult(symbol=symbol, signal="BUY", rsi_value=round(rsi, 2),
                            latest_price=latest_price, strategy_name=strategy_name,
                            message=f"RSI oversold ({round(rsi, 1)} <= {oversold}).")
    if rsi >= overbought:
        return SignalResult(symbol=symbol, signal="SELL", rsi_value=round(rsi, 2),
                            latest_price=latest_price, strategy_name=strategy_name,
                            message=f"RSI overbought ({round(rsi, 1)} >= {overbought}).")
    return SignalResult(symbol=symbol, signal="HOLD", rsi_value=round(rsi, 2),
                        latest_price=latest_price, strategy_name=strategy_name,
                        message=f"RSI neutral ({round(rsi, 1)}).")


def evaluate_bollinger(
    symbol: str,
    prices: list[float],
    strategy_name: str,
    window: int = 20,
    num_std: float = 2.0,
) -> SignalResult:
    """ボリンジャーバンドを判定し、下限割れ→BUY、上限超え→SELL を返す。

    Args:
        symbol: 銘柄コード。
        prices: 時系列価格リスト（末尾が最新）。
        strategy_name: 戦略名。
        window: 移動平均期間（デフォルト20）。
        num_std: 標準偏差倍率（デフォルト2.0）。

    Returns:
        SignalResult。
    """
    latest_price = prices[-1] if prices else None
    bb = compute_bollinger(prices, window, num_std)
    if bb is None:
        return SignalResult(symbol=symbol, signal="HOLD", latest_price=latest_price,
                            strategy_name=strategy_name, message=f"Insufficient data: need {window} candles.")
    upper, middle, lower = bb
    if latest_price and latest_price <= lower:
        return SignalResult(symbol=symbol, signal="BUY", bb_upper=round(upper, 2),
                            bb_middle=round(middle, 2), bb_lower=round(lower, 2),
                            latest_price=latest_price, strategy_name=strategy_name,
                            message=f"Price below lower band ({round(latest_price, 2)} <= {round(lower, 2)}).")
    if latest_price and latest_price >= upper:
        return SignalResult(symbol=symbol, signal="SELL", bb_upper=round(upper, 2),
                            bb_middle=round(middle, 2), bb_lower=round(lower, 2),
                            latest_price=latest_price, strategy_name=strategy_name,
                            message=f"Price above upper band ({round(latest_price, 2)} >= {round(upper, 2)}).")
    return SignalResult(symbol=symbol, signal="HOLD", bb_upper=round(upper, 2),
                        bb_middle=round(middle, 2), bb_lower=round(lower, 2),
                        latest_price=latest_price, strategy_name=strategy_name,
                        message=f"Price within bands.")


def evaluate_macd(
    symbol: str,
    prices: list[float],
    strategy_name: str,
    fast: int = 12,
    slow: int = 26,
    signal_period: int = 9,
) -> SignalResult:
    """MACD を判定し、ゴールデンクロス→BUY、デッドクロス→SELL を返す。

    Args:
        symbol: 銘柄コード。
        prices: 時系列価格リスト（末尾が最新）。
        strategy_name: 戦略名。
        fast: 短期EMA期間（デフォルト12）。
        slow: 長期EMA期間（デフォルト26）。
        signal_period: シグナル期間（デフォルト9）。

    Returns:
        SignalResult。
    """
    latest_price = prices[-1] if prices else None
    result = compute_macd(prices, fast, slow, signal_period)
    if result is None:
        return SignalResult(symbol=symbol, signal="HOLD", latest_price=latest_price,
                            strategy_name=strategy_name, message=f"Insufficient data: need {slow + signal_period} candles.")

    macd_line, signal_line, histogram = result
    # 前足のMACDも計算してクロス判定
    prev = compute_macd(prices[:-1], fast, slow, signal_period)
    if prev is not None:
        prev_macd, prev_signal, _ = prev
        if prev_macd <= prev_signal and macd_line > signal_line:
            return SignalResult(symbol=symbol, signal="BUY",
                                macd_line=round(macd_line, 4), macd_signal=round(signal_line, 4),
                                macd_histogram=round(histogram, 4),
                                latest_price=latest_price, strategy_name=strategy_name,
                                message="MACD golden cross.")
        if prev_macd >= prev_signal and macd_line < signal_line:
            return SignalResult(symbol=symbol, signal="SELL",
                                macd_line=round(macd_line, 4), macd_signal=round(signal_line, 4),
                                macd_histogram=round(histogram, 4),
                                latest_price=latest_price, strategy_name=strategy_name,
                                message="MACD dead cross.")

    direction = "above" if macd_line > signal_line else "below"
    return SignalResult(symbol=symbol, signal="HOLD",
                        macd_line=round(macd_line, 4), macd_signal=round(signal_line, 4),
                        macd_histogram=round(histogram, 4),
                        latest_price=latest_price, strategy_name=strategy_name,
                        message=f"MACD {direction} signal. No crossover.")


# 戦略タイプ → 評価関数のディスパッチ
_STRATEGY_EVALUATORS = {
    "sma_crossover": evaluate_sma_crossover,
    "rsi": evaluate_rsi,
    "bollinger": evaluate_bollinger,
    "macd": evaluate_macd,
}


def _estimate_candle_count(strategy_type: str, params: dict) -> int:
    """戦略タイプとパラメータから必要なローソク足数を推定する。"""
    if strategy_type == "sma_crossover":
        return max(params.get("short_window", 5), params.get("long_window", 20)) + 10
    if strategy_type == "rsi":
        return params.get("window", 14) + 10
    if strategy_type == "bollinger":
        return params.get("window", 20) + 10
    if strategy_type == "macd":
        return params.get("slow", 26) + params.get("signal_period", 9) + 10
    return 50  # デフォルト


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
        後方互換用。新規コードは evaluate_batch を使用すること。

        Args:
            symbol: 銘柄コード。
            strategy_name: 戦略の表示名。
            short_window: 短期 MA の期間。
            long_window: 長期 MA の期間。
            ktype: ローソク足種別（デフォルト K_DAY）。

        Returns:
            シグナル判定結果を含む SignalResult。
        """
        return self._run_primary(symbol, strategy_name, "sma_crossover",
                                 {"short_window": short_window, "long_window": long_window}, ktype)

    def evaluate_batch(
        self,
        requests: list[dict],
    ) -> list[SignalResult]:
        """複数銘柄のシグナルを単一の OpenQuoteContext で一括評価する。

        Args:
            requests: 各要素は {"symbol", "strategy_name", "strategy_type",
                      "ktype", **params} を含む辞書。

        Returns:
            各リクエストに対応する SignalResult のリスト（順序保持）。
        """
        # (symbol, ktype, count) ごとに一意な candle リクエストを収集
        candle_specs: dict[tuple[str, str, int], int] = {}
        candle_requests: list[tuple[str, str, int]] = []
        eval_targets: list[dict] = []

        for req in requests:
            symbol = str(req["symbol"])
            ktype = str(req.get("ktype", "K_DAY"))
            strategy_type = str(req.get("strategy_type", "sma_crossover"))
            strategy_name = str(req["strategy_name"])
            count = _estimate_candle_count(strategy_type, req)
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

        candle_results = BrokerService(self.settings).get_market_candles_batch(candle_requests)

        results: list[SignalResult] = []
        for tgt in eval_targets:
            cr = candle_results[tgt["candle_idx"]] if tgt["candle_idx"] < len(candle_results) else None
            if cr is None or cr.status != "ok":
                results.append(SignalResult(
                    symbol=tgt["symbol"], signal="HOLD",
                    strategy_name=tgt["strategy_name"],
                    message=f"Candle fetch failed: {cr.message if cr else 'no result'}",
                ))
                continue
            prices = [float(r["close"]) for r in cr.rows if "close" in r]
            evaluator = _STRATEGY_EVALUATORS.get(tgt["strategy_type"], evaluate_sma_crossover)
            params = tgt["params"].copy()
            params.pop("qty", None)  # qtyは売買パラメータで戦略パラメータではない
            results.append(evaluator(
                symbol=cr.symbol, prices=prices,
                strategy_name=tgt["strategy_name"], **params,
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
        strategy_type: str,
        params: dict,
        ktype: str = "K_DAY",
    ) -> SignalResult:
        """戦略タイプに応じた一次判定を実行する。

        Args:
            symbol: 銘柄コード。
            strategy_name: 戦略の表示名。
            strategy_type: 戦略タイプ（sma_crossover / rsi / bollinger / macd）。
            params: 戦略パラメータ。
            ktype: ローソク足種別。
        """
        evaluator = _STRATEGY_EVALUATORS.get(strategy_type)
        if evaluator is None:
            return SignalResult(symbol=symbol, signal="HOLD", strategy_name=strategy_name,
                                message=f"Unknown strategy type: {strategy_type}")

        # 必要なローソク足数を推定
        count = _estimate_candle_count(strategy_type, params)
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
        return evaluator(
            symbol=symbol,
            prices=prices,
            strategy_name=strategy_name,
            **{k: v for k, v in params.items() if k not in ("qty", "ktype")},
        )
