"""売買シグナル評価サービス。

- 純関数の指標計算（compute_*）
- OHLCV を受け取る evaluator 群（戦略ごとに 1 関数）
- 共通フィルタ層（出来高 / ATR / トレンド）
- 同銘柄で複数戦略がシグナルを出した場合の集約（信頼度スコア基準）
"""

from __future__ import annotations

import abc
import logging
from datetime import datetime
from typing import Any, Callable

from app.core.config import Settings
from app.schemas.signal import SignalConfidence, SignalResult
from app.services.broker_service import BrokerService
from app.services.moomoo_client import MoomooClient
from app.services.trading_profile import TradingProfile

logger = logging.getLogger(__name__)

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
# 純関数：基本指標計算
# ---------------------------------------------------------------------------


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


def compute_bollinger(
    prices: list[float], window: int = 20, num_std: float = 2.0
) -> tuple[float, float, float] | None:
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


def compute_macd(
    prices: list[float], fast: int = 12, slow: int = 26, signal_period: int = 9
) -> tuple[float, float, float] | None:
    """MACDを計算する。

    Args:
        prices: 時系列価格リスト（末尾が最新）。
        fast: 短期EMAの期間（デフォルト12）。
        slow: 長期EMAの期間（デフォルト26）。
        signal_period: シグナル線の期間（デフォルト9）。

    Returns:
        (macd_line, signal_line, histogram) のタプル。データ不足の場合は None。
    """
    if len(prices) < slow + signal_period:
        return None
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
    ema_signal = sum(macd_values[:signal_period]) / signal_period
    for v in macd_values[signal_period:]:
        ema_signal = (v - ema_signal) * multiplier_sig + ema_signal
    histogram = macd_line - ema_signal
    return (macd_line, ema_signal, histogram)


def compute_atr(
    highs: list[float], lows: list[float], closes: list[float], window: int = 14
) -> float | None:
    """Average True Range（平均真の値幅）を計算する。

    Args:
        highs: 高値の時系列。
        lows: 安値の時系列。
        closes: 終値の時系列。
        window: ATR の期間（デフォルト14）。

    Returns:
        ATR 値。データ不足の場合は None。
    """
    if len(highs) < window + 1 or len(lows) < window + 1 or len(closes) < window + 1:
        return None
    trs: list[float] = []
    for i in range(1, len(closes)):
        tr = max(
            highs[i] - lows[i],
            abs(highs[i] - closes[i - 1]),
            abs(lows[i] - closes[i - 1]),
        )
        trs.append(tr)
    if len(trs) < window:
        return None
    return sum(trs[-window:]) / window


# ---------------------------------------------------------------------------
# OHLCV ヘルパ
# ---------------------------------------------------------------------------


def _f(value: Any) -> float | None:
    """安全に float 化する（None や不正値で None を返す）。"""
    if value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _extract(candles: list[dict], key: str) -> list[float]:
    """指定キーの値を float として抽出する。欠損行はスキップ。"""
    out: list[float] = []
    for c in candles:
        v = _f(c.get(key))
        if v is not None:
            out.append(v)
    return out


def _last_close(candles: list[dict]) -> float | None:
    """最新足の終値を返す（取得不可なら None）。"""
    if not candles:
        return None
    return _f(candles[-1].get("close"))


def _today_intraday_candles(candles: list[dict], now_et: datetime | None = None) -> list[dict]:
    """米国市場の当日（ET）に属する足のみを抽出する。

    寄付き 09:30 ET 〜 直近までを使う想定。time_key が無い場合は全件返す。

    Args:
        candles: ローソク足データ。
        now_et: テスト用の現在時刻（ET）。未指定時は現在時刻を使用。

    Returns:
        当日（米国東部時間ベース）の足リスト。
    """
    if not candles:
        return []
    sample = candles[-1].get("time_key") or candles[-1].get("update_time") or ""
    if not sample:
        return list(candles)

    # moomoo の time_key は ET 表記（ナイーブ）として扱う。
    def _parse(ts: str) -> datetime | None:
        if not ts:
            return None
        try:
            return datetime.fromisoformat(str(ts).replace("Z", "+00:00"))
        except Exception:
            return None

    last_dt = _parse(sample)
    if last_dt is None:
        return list(candles)
    target_date = last_dt.date()
    out: list[dict] = []
    for c in candles:
        ts = c.get("time_key") or c.get("update_time")
        dt = _parse(str(ts) if ts else "")
        if dt is None:
            continue
        if dt.date() == target_date:
            out.append(c)
    return out or list(candles)


# ---------------------------------------------------------------------------
# 共通フィルタ
# ---------------------------------------------------------------------------

# 共通フィルタ専用のパラメータキー。evaluator 関数には渡さない。
_COMMON_FILTER_PARAM_KEYS: frozenset[str] = frozenset(
    {"volume_multiplier", "max_atr_pct", "trend_window"}
)


def _passes_volume_filter(candles: list[dict], multiplier: float = 1.0, lookback: int = 20) -> bool:
    """当日イントラデイ足の出来高をもとに出来高フィルタを判定する。

    過去20本に前日RTHの高出来高が混じると市場開始直後は永遠に通過できないため、
    当日足のみを対象として比較する。当日足が lookback 本に満たない場合は全件を使う。

    判定対象は「最新の完了済み足」(intraday[-2]) を使い、現在進行中の未完了足を除外する。

    Args:
        candles: ローソク足データ（複数日含んでよい）。
        multiplier: 平均出来高に対する倍率。
        lookback: 平均算出に使う本数の上限。

    Returns:
        条件を満たす場合 True。データ不足の場合は False。
    """
    intraday = _today_intraday_candles(candles)
    # 当日足が少ない場合は全足にフォールバックする。
    target = intraday if len(intraday) >= 3 else candles
    volumes = _extract(target, "volume")
    # 最低3本（平均用1本以上＋判定対象1本＋進行中1本）必要。
    if len(volumes) < 3:
        return False
    # volumes[-1] は現在進行中の足のため除外。volumes[-2] を判定対象とする。
    history = volumes[:-2]
    if not history:
        return False
    window = history[-lookback:] if len(history) > lookback else history
    avg = sum(window) / len(window)
    if avg <= 0:
        return False
    return volumes[-2] >= avg * multiplier


def _passes_atr_filter(candles: list[dict], max_atr_pct: float = 3.0, window: int = 14) -> bool:
    """ATR% が上限以下か判定する（ボラ過大を除外）。

    Args:
        candles: ローソク足データ。
        max_atr_pct: ATR% の上限（既定 3.0%）。
        window: ATR 期間。

    Returns:
        条件を満たす場合 True。データ不足の場合は False。
    """
    highs = _extract(candles, "high")
    lows = _extract(candles, "low")
    closes = _extract(candles, "close")
    atr = compute_atr(highs, lows, closes, window)
    if atr is None or not closes or closes[-1] <= 0:
        return False
    atr_pct = atr / closes[-1] * 100.0
    return atr_pct <= max_atr_pct


def _passes_trend_filter(candles: list[dict], signal: str, window: int = 50) -> bool:
    """同足 EMA トレンドと売買方向が一致するか判定する。

    BUY なら最新終値 > EMA、SELL なら最新終値 < EMA を要求する。

    Args:
        candles: ローソク足データ。
        signal: BUY / SELL。
        window: EMA の期間（既定 50）。

    Returns:
        条件を満たす場合 True。
    """
    closes = _extract(candles, "close")
    ema = compute_ema(closes, window)
    if ema is None or not closes:
        return False
    last = closes[-1]
    if signal == "BUY":
        return last > ema
    if signal == "SELL":
        return last < ema
    return True


def _apply_common_filters(
    result: SignalResult,
    candles: list[dict],
    params: dict | None = None,
) -> SignalResult:
    """BUY/SELL 結果に共通フィルタを適用する。

    フィルタ不通過の場合は HOLD に降格させ、`message` に理由を残す。
    HOLD はそのまま返す。

    Args:
        result: evaluator 一次判定結果。
        candles: ローソク足データ（フィルタ評価に使用）。
        params: 戦略パラメータ（フィルタ設定の上書きに使用）。

    Returns:
        フィルタ済みの SignalResult。
    """
    if result.signal not in ("BUY", "SELL"):
        return result

    p = params or {}
    volume_multiplier = float(p.get("volume_multiplier", 1.0))
    max_atr_pct = float(p.get("max_atr_pct", 3.0))
    trend_window = int(p.get("trend_window", 50))

    if volume_multiplier > 0 and not _passes_volume_filter(candles, multiplier=volume_multiplier):
        msg = f"{result.message} | Filtered: low volume."
        logger.info("Signal for %s filtered: %s", result.symbol, msg)
        return result.model_copy(update={
            "signal": "HOLD",
            "score": 0.0,
            "message": msg,
        })

    if max_atr_pct > 0 and not _passes_atr_filter(candles, max_atr_pct=max_atr_pct):
        msg = f"{result.message} | Filtered: ATR too high."
        logger.info("Signal for %s filtered: %s", result.symbol, msg)
        return result.model_copy(update={
            "signal": "HOLD",
            "score": 0.0,
            "message": msg,
        })

    if trend_window > 0 and not _passes_trend_filter(candles, result.signal, window=trend_window):
        msg = f"{result.message} | Filtered: trend mismatch."
        logger.info("Signal for %s filtered: %s", result.symbol, msg)
        return result.model_copy(update={
            "signal": "HOLD",
            "score": 0.0,
            "message": msg,
        })

    return result


# ---------------------------------------------------------------------------
# Evaluator: 既存戦略（改良版）
# ---------------------------------------------------------------------------


def evaluate_sma_crossover(
    symbol: str,
    prices: list[float],
    strategy_name: str,
    short_window: int = 5,
    long_window: int = 20,
) -> SignalResult:
    """SMA クロスオーバーを判定する（バックテスト用・終値リスト直接入力）。

    バックテスト等で終値リストのみから判定したい場合に利用する後方互換 API。
    ライブ運用では candles ベースの evaluator を使用すること。

    Args:
        symbol: 銘柄コード。
        prices: 終値の時系列。
        strategy_name: 戦略の表示名。
        short_window: 短期 MA の期間。
        long_window: 長期 MA の期間。

    Returns:
        シグナル判定結果。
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
                symbol=symbol, signal="BUY",
                short_ma=round(short_ma, 4), long_ma=round(long_ma, 4),
                latest_price=latest_price, strategy_name=strategy_name,
                score=0.5, message="Golden cross detected.",
            )
        if prev_short >= prev_long and short_ma < long_ma:
            return SignalResult(
                symbol=symbol, signal="SELL",
                short_ma=round(short_ma, 4), long_ma=round(long_ma, 4),
                latest_price=latest_price, strategy_name=strategy_name,
                score=0.5, message="Dead cross detected.",
            )

    direction = "above" if short_ma > long_ma else "below"
    return SignalResult(
        symbol=symbol, signal="HOLD",
        short_ma=round(short_ma, 4), long_ma=round(long_ma, 4),
        latest_price=latest_price, strategy_name=strategy_name,
        message=f"Short MA {direction} Long MA. No crossover.",
    )


def evaluate_rsi_v2(
    symbol: str,
    candles: list[dict],
    strategy_name: str,
    window: int = 14,
    oversold: int = 25,
    overbought: int = 75,
) -> SignalResult:
    """RSI 逆張り（改良版）。RSI＋同足 EMA50 トレンドフィルタ。

    強トレンド中の逆張りを避けるため、最終的に共通フィルタの
    トレンド判定で BUY/SELL を絞り込む。

    Args:
        symbol: 銘柄コード。
        candles: ローソク足データ。
        strategy_name: 戦略の表示名。
        window: RSI 期間。
        oversold: 売られすぎ閾値。
        overbought: 買われすぎ閾値。

    Returns:
        シグナル判定結果。
    """
    closes = _extract(candles, "close")
    latest_price = closes[-1] if closes else None
    rsi = compute_rsi(closes, window)
    if rsi is None:
        return SignalResult(
            symbol=symbol, signal="HOLD", latest_price=latest_price,
            strategy_name=strategy_name,
            message=f"Insufficient data: need {window + 1} candles.",
        )

    if rsi <= oversold:
        # スコアは 0.4〜0.9 の範囲で、閾値からの距離に比例。
        score = min(0.9, 0.4 + (oversold - rsi) / max(oversold, 1) * 0.5)
        return SignalResult(
            symbol=symbol, signal="BUY", rsi_value=round(rsi, 2),
            latest_price=latest_price, strategy_name=strategy_name,
            score=round(score, 3),
            message=f"RSI oversold ({round(rsi, 1)} <= {oversold}).",
        )
    if rsi >= overbought:
        score = min(0.9, 0.4 + (rsi - overbought) / max(100 - overbought, 1) * 0.5)
        return SignalResult(
            symbol=symbol, signal="SELL", rsi_value=round(rsi, 2),
            latest_price=latest_price, strategy_name=strategy_name,
            score=round(score, 3),
            message=f"RSI overbought ({round(rsi, 1)} >= {overbought}).",
        )
    return SignalResult(
        symbol=symbol, signal="HOLD", rsi_value=round(rsi, 2),
        latest_price=latest_price, strategy_name=strategy_name,
        message=f"RSI neutral ({round(rsi, 1)}).",
    )


def evaluate_macd_v2(
    symbol: str,
    candles: list[dict],
    strategy_name: str,
    fast: int = 12,
    slow: int = 26,
    signal_period: int = 9,
) -> SignalResult:
    """MACD 改良版。クロス＋ゼロライン超え＋ヒストグラム拡大を要求する。

    クロスのみのダマシを避けるため、以下のすべてを満たした場合のみ発火する。
    - 直近でゴールデン/デッドクロスが発生
    - MACD 線がゼロをまたぐか同方向
    - ヒストグラムが前足より勢いを増している

    Args:
        symbol: 銘柄コード。
        candles: ローソク足データ。
        strategy_name: 戦略の表示名。
        fast: 短期 EMA の期間。
        slow: 長期 EMA の期間。
        signal_period: シグナル線の期間。

    Returns:
        シグナル判定結果。
    """
    closes = _extract(candles, "close")
    latest_price = closes[-1] if closes else None
    cur = compute_macd(closes, fast, slow, signal_period)
    prev = compute_macd(closes[:-1], fast, slow, signal_period) if len(closes) > 1 else None
    if cur is None:
        return SignalResult(
            symbol=symbol, signal="HOLD", latest_price=latest_price,
            strategy_name=strategy_name,
            message=f"Insufficient data: need {slow + signal_period} candles.",
        )
    macd_line, signal_line, hist = cur

    if prev is not None:
        prev_macd, prev_signal, prev_hist = prev
        crossed_up = prev_macd <= prev_signal and macd_line > signal_line
        crossed_down = prev_macd >= prev_signal and macd_line < signal_line
        hist_expanding_up = hist > prev_hist and hist > 0
        hist_expanding_down = hist < prev_hist and hist < 0

        if crossed_up and macd_line > 0 and hist_expanding_up:
            score = min(0.9, 0.5 + abs(hist) / max(abs(macd_line), 1e-6) * 0.4)
            return SignalResult(
                symbol=symbol, signal="BUY",
                macd_line=round(macd_line, 4), macd_signal=round(signal_line, 4),
                macd_histogram=round(hist, 4),
                latest_price=latest_price, strategy_name=strategy_name,
                score=round(score, 3),
                message="MACD bullish: cross + above-zero + histogram expanding.",
            )
        if crossed_down and macd_line < 0 and hist_expanding_down:
            score = min(0.9, 0.5 + abs(hist) / max(abs(macd_line), 1e-6) * 0.4)
            return SignalResult(
                symbol=symbol, signal="SELL",
                macd_line=round(macd_line, 4), macd_signal=round(signal_line, 4),
                macd_histogram=round(hist, 4),
                latest_price=latest_price, strategy_name=strategy_name,
                score=round(score, 3),
                message="MACD bearish: cross + below-zero + histogram expanding.",
            )

    direction = "above" if macd_line > signal_line else "below"
    return SignalResult(
        symbol=symbol, signal="HOLD",
        macd_line=round(macd_line, 4), macd_signal=round(signal_line, 4),
        macd_histogram=round(hist, 4),
        latest_price=latest_price, strategy_name=strategy_name,
        message=f"MACD {direction} signal. No qualifying setup.",
    )


def evaluate_squeeze_breakout(
    symbol: str,
    candles: list[dict],
    strategy_name: str,
    window: int = 20,
    num_std: float = 2.0,
    squeeze_lookback: int = 20,
) -> SignalResult:
    """ボリンジャースクイーズ→拡大ブレイクで順張りエントリーする。

    直近 squeeze_lookback 本のバンド幅と比較して現足が最も狭い水準近辺にあり、
    かつ最新足が上方／下方ブレイクしたら発火する。

    Args:
        symbol: 銘柄コード。
        candles: ローソク足データ。
        strategy_name: 戦略の表示名。
        window: ボリンジャー計算期間。
        num_std: 標準偏差倍率。
        squeeze_lookback: 直近のバンド幅比較に使う本数。

    Returns:
        シグナル判定結果。
    """
    closes = _extract(candles, "close")
    latest_price = closes[-1] if closes else None
    bb = compute_bollinger(closes, window, num_std)
    prev_bb = compute_bollinger(closes[:-1], window, num_std) if len(closes) > 1 else None
    if bb is None or prev_bb is None or len(closes) < window + squeeze_lookback:
        return SignalResult(
            symbol=symbol, signal="HOLD", latest_price=latest_price,
            strategy_name=strategy_name,
            message=f"Insufficient data: need {window + squeeze_lookback} candles.",
        )
    upper, middle, lower = bb
    prev_upper, _prev_middle, prev_lower = prev_bb

    # 直近 squeeze_lookback 本のバンド幅履歴を作り、最小幅近傍にあるか確認する。
    widths: list[float] = []
    for i in range(squeeze_lookback):
        end_idx = len(closes) - i
        sub = closes[:end_idx]
        b = compute_bollinger(sub, window, num_std)
        if b is None:
            continue
        widths.append(b[0] - b[2])
    if not widths:
        return SignalResult(
            symbol=symbol, signal="HOLD", latest_price=latest_price,
            strategy_name=strategy_name,
            bb_upper=round(upper, 2), bb_middle=round(middle, 2), bb_lower=round(lower, 2),
            message="Squeeze history unavailable.",
        )
    min_width = min(widths)
    cur_width = upper - lower
    prev_width = prev_upper - prev_lower
    in_squeeze = prev_width <= min_width * 1.2 if min_width > 0 else False
    expanding = cur_width > prev_width

    if in_squeeze and expanding and latest_price is not None:
        if latest_price > upper:
            score = min(0.9, 0.5 + (cur_width - prev_width) / max(prev_width, 1e-6) * 0.4)
            return SignalResult(
                symbol=symbol, signal="BUY",
                bb_upper=round(upper, 2), bb_middle=round(middle, 2), bb_lower=round(lower, 2),
                latest_price=latest_price, strategy_name=strategy_name,
                score=round(score, 3),
                message="Squeeze breakout up.",
            )
        if latest_price < lower:
            score = min(0.9, 0.5 + (cur_width - prev_width) / max(prev_width, 1e-6) * 0.4)
            return SignalResult(
                symbol=symbol, signal="SELL",
                bb_upper=round(upper, 2), bb_middle=round(middle, 2), bb_lower=round(lower, 2),
                latest_price=latest_price, strategy_name=strategy_name,
                score=round(score, 3),
                message="Squeeze breakout down.",
            )

    return SignalResult(
        symbol=symbol, signal="HOLD",
        bb_upper=round(upper, 2), bb_middle=round(middle, 2), bb_lower=round(lower, 2),
        latest_price=latest_price, strategy_name=strategy_name,
        message="No qualifying squeeze breakout.",
    )


def evaluate_ema_pullback(
    symbol: str,
    candles: list[dict],
    strategy_name: str,
    fast_ema: int = 20,
    slow_ema: int = 50,
    pullback_pct: float = 0.4,
) -> SignalResult:
    """EMA トレンド方向への押し目買い／戻り売り。

    fast_ema が slow_ema を上回り上昇トレンド中で、終値が fast_ema 付近まで
    押し戻したら BUY。逆も同様で SELL。

    Args:
        symbol: 銘柄コード。
        candles: ローソク足データ。
        strategy_name: 戦略の表示名。
        fast_ema: 短期 EMA の期間。
        slow_ema: 長期 EMA の期間。
        pullback_pct: fast_ema との接近許容率（%）。

    Returns:
        シグナル判定結果。
    """
    closes = _extract(candles, "close")
    latest_price = closes[-1] if closes else None
    fast = compute_ema(closes, fast_ema)
    slow = compute_ema(closes, slow_ema)
    if fast is None or slow is None or latest_price is None:
        return SignalResult(
            symbol=symbol, signal="HOLD", latest_price=latest_price,
            strategy_name=strategy_name,
            message=f"Insufficient data: need {slow_ema} candles.",
        )

    distance_pct = abs(latest_price - fast) / fast * 100.0 if fast > 0 else 100.0
    near_fast = distance_pct <= pullback_pct

    if fast > slow and near_fast and latest_price >= fast:
        score = max(0.4, 0.8 - distance_pct / max(pullback_pct, 0.01) * 0.3)
        return SignalResult(
            symbol=symbol, signal="BUY",
            ema_value=round(fast, 4),
            latest_price=latest_price, strategy_name=strategy_name,
            score=round(score, 3),
            message=f"Uptrend pullback to EMA{fast_ema} ({round(distance_pct, 2)}%).",
        )
    if fast < slow and near_fast and latest_price <= fast:
        score = max(0.4, 0.8 - distance_pct / max(pullback_pct, 0.01) * 0.3)
        return SignalResult(
            symbol=symbol, signal="SELL",
            ema_value=round(fast, 4),
            latest_price=latest_price, strategy_name=strategy_name,
            score=round(score, 3),
            message=f"Downtrend rebound to EMA{fast_ema} ({round(distance_pct, 2)}%).",
        )
    return SignalResult(
        symbol=symbol, signal="HOLD",
        ema_value=round(fast, 4),
        latest_price=latest_price, strategy_name=strategy_name,
        message="No pullback setup.",
    )


def evaluate_vwap_reversion(
    symbol: str,
    candles: list[dict],
    strategy_name: str,
    deviation_sigma: float = 1.5,
) -> SignalResult:
    """当日 VWAP からの乖離で逆張りエントリーする。

    当日の累積出来高加重平均価格（VWAP）と、当日終値の標準偏差から
    バンドを作り、価格が下バンドを割れたら BUY、上バンドを抜けたら SELL。

    Args:
        symbol: 銘柄コード。
        candles: ローソク足データ（複数日含む可）。
        strategy_name: 戦略の表示名。
        deviation_sigma: バンド幅（VWAP からの σ 倍数）。

    Returns:
        シグナル判定結果。
    """
    intraday = _today_intraday_candles(candles)
    if len(intraday) < 5:
        last = _last_close(candles)
        return SignalResult(
            symbol=symbol, signal="HOLD", latest_price=last,
            strategy_name=strategy_name,
            message="Not enough intraday candles for VWAP.",
        )

    cum_vol = 0.0
    cum_pv = 0.0
    typical_prices: list[float] = []
    for c in intraday:
        h = _f(c.get("high"))
        low = _f(c.get("low"))
        cl = _f(c.get("close"))
        v = _f(c.get("volume"))
        if h is None or low is None or cl is None or v is None or v <= 0:
            continue
        typical = (h + low + cl) / 3.0
        cum_pv += typical * v
        cum_vol += v
        typical_prices.append(typical)

    if cum_vol <= 0 or not typical_prices:
        last = _last_close(candles)
        return SignalResult(
            symbol=symbol, signal="HOLD", latest_price=last,
            strategy_name=strategy_name,
            message="VWAP unavailable (zero volume).",
        )
    vwap = cum_pv / cum_vol
    mean = sum(typical_prices) / len(typical_prices)
    variance = sum((p - mean) ** 2 for p in typical_prices) / len(typical_prices)
    std = variance ** 0.5
    upper_band = vwap + deviation_sigma * std
    lower_band = vwap - deviation_sigma * std
    last = _f(intraday[-1].get("close"))

    if last is None:
        return SignalResult(
            symbol=symbol, signal="HOLD", latest_price=last,
            strategy_name=strategy_name, message="No latest close.",
        )
    if last <= lower_band:
        gap = (lower_band - last) / max(std, 1e-6)
        score = min(0.9, 0.4 + min(gap, 2.0) * 0.25)
        return SignalResult(
            symbol=symbol, signal="BUY",
            vwap_value=round(vwap, 4),
            latest_price=last, strategy_name=strategy_name,
            score=round(score, 3),
            message=f"Below VWAP -{deviation_sigma}σ.",
        )
    if last >= upper_band:
        gap = (last - upper_band) / max(std, 1e-6)
        score = min(0.9, 0.4 + min(gap, 2.0) * 0.25)
        return SignalResult(
            symbol=symbol, signal="SELL",
            vwap_value=round(vwap, 4),
            latest_price=last, strategy_name=strategy_name,
            score=round(score, 3),
            message=f"Above VWAP +{deviation_sigma}σ.",
        )
    return SignalResult(
        symbol=symbol, signal="HOLD",
        vwap_value=round(vwap, 4),
        latest_price=last, strategy_name=strategy_name,
        message="Within VWAP band.",
    )


def evaluate_orb_breakout(
    symbol: str,
    candles: list[dict],
    strategy_name: str,
    opening_minutes: int = 30,
    candle_minutes: int = 5,
) -> SignalResult:
    """寄付き Opening Range Breakout（ORB）戦略。

    当日寄付き後 opening_minutes 分のレンジ高安をブレイクしたら順張り。
    レンジ確定前は HOLD。

    Args:
        symbol: 銘柄コード。
        candles: ローソク足データ（5分足想定）。
        strategy_name: 戦略の表示名。
        opening_minutes: オープニングレンジを形成する分数。
        candle_minutes: ローソク足の分数（例：5分足なら 5）。

    Returns:
        シグナル判定結果。
    """
    intraday = _today_intraday_candles(candles)
    bars_for_range = max(1, opening_minutes // max(candle_minutes, 1))
    if len(intraday) <= bars_for_range:
        last = _last_close(candles)
        return SignalResult(
            symbol=symbol, signal="HOLD", latest_price=last,
            strategy_name=strategy_name,
            message=f"Building opening range ({len(intraday)}/{bars_for_range}).",
        )

    range_bars = intraday[:bars_for_range]
    highs = [_f(b.get("high")) for b in range_bars]
    lows = [_f(b.get("low")) for b in range_bars]
    highs_clean = [h for h in highs if h is not None]
    lows_clean = [low for low in lows if low is not None]
    if not highs_clean or not lows_clean:
        last = _last_close(candles)
        return SignalResult(
            symbol=symbol, signal="HOLD", latest_price=last,
            strategy_name=strategy_name, message="Opening range unavailable.",
        )
    or_high = max(highs_clean)
    or_low = min(lows_clean)
    last = _f(intraday[-1].get("close"))
    if last is None:
        return SignalResult(
            symbol=symbol, signal="HOLD", latest_price=last,
            strategy_name=strategy_name, message="No latest close.",
        )

    or_width = or_high - or_low
    if last > or_high and or_width > 0:
        score = min(0.9, 0.5 + (last - or_high) / or_width * 0.4)
        return SignalResult(
            symbol=symbol, signal="BUY",
            orb_high=round(or_high, 2), orb_low=round(or_low, 2),
            latest_price=last, strategy_name=strategy_name,
            score=round(score, 3),
            message=f"Break above opening range high ({round(or_high, 2)}).",
        )
    if last < or_low and or_width > 0:
        score = min(0.9, 0.5 + (or_low - last) / or_width * 0.4)
        return SignalResult(
            symbol=symbol, signal="SELL",
            orb_high=round(or_high, 2), orb_low=round(or_low, 2),
            latest_price=last, strategy_name=strategy_name,
            score=round(score, 3),
            message=f"Break below opening range low ({round(or_low, 2)}).",
        )
    return SignalResult(
        symbol=symbol, signal="HOLD",
        orb_high=round(or_high, 2), orb_low=round(or_low, 2),
        latest_price=last, strategy_name=strategy_name,
        message="Inside opening range.",
    )


# ---------------------------------------------------------------------------
# Evaluator: バックテスト互換用ラッパ
# ---------------------------------------------------------------------------


def _run_legacy_sma(symbol: str, candles: list[dict], strategy_name: str, **params: Any) -> SignalResult:
    """新シグネチャ用の旧 SMA evaluator ラッパ。"""
    closes = _extract(candles, "close")
    return evaluate_sma_crossover(
        symbol=symbol,
        prices=closes,
        strategy_name=strategy_name,
        short_window=int(params.get("short_window", 5)),
        long_window=int(params.get("long_window", 20)),
    )


# ---------------------------------------------------------------------------
# 戦略ディスパッチ
# ---------------------------------------------------------------------------


EvaluatorFn = Callable[..., SignalResult]

_STRATEGY_EVALUATORS: dict[str, EvaluatorFn] = {
    "rsi": evaluate_rsi_v2,
    "macd": evaluate_macd_v2,
    "squeeze_breakout": evaluate_squeeze_breakout,
    "ema_pullback": evaluate_ema_pullback,
    "vwap_reversion": evaluate_vwap_reversion,
    "orb_breakout": evaluate_orb_breakout,
    "sma_crossover": _run_legacy_sma,  # 後方互換のため残す（バックテスト等から参照）
    # 旧 bollinger は squeeze_breakout で置換するが、入力 type が来た場合はフォールバック。
    "bollinger": evaluate_squeeze_breakout,
}


def _estimate_candle_count(strategy_type: str, params: dict) -> int:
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


# ---------------------------------------------------------------------------
# SignalService
# ---------------------------------------------------------------------------


class SignalService:
    """売買シグナル評価のビジネスロジックを集約するサービス。"""

    def __init__(self, settings: Settings, profile: "TradingProfile | None" = None) -> None:
        self.settings = settings
        self._profile = profile
        self._secondary_judge: SecondaryJudge = PassThroughJudge()


    def _make_broker(self) -> BrokerService:
        """TradingProfile が注入されていればそれを使用して BrokerService を生成する。"""
        if self._profile is not None:
            client = MoomooClient(self.settings.moomoo_opend_host, self.settings.moomoo_opend_port)
            return BrokerService(client, self._profile)
        client = MoomooClient(self.settings.moomoo_opend_host, self.settings.moomoo_opend_port)
        profile = TradingProfile.create(client, self.settings)
        return BrokerService(client, profile)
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
            evaluator = _STRATEGY_EVALUATORS.get(tgt["strategy_type"])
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
                if k not in _COMMON_FILTER_PARAM_KEYS and k != "qty"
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
                closes = _extract(cr.rows, "close")
                primary = evaluator(
                    symbol=cr.symbol,
                    prices=closes,
                    strategy_name=tgt["strategy_name"],
                    **evaluator_params,
                )
            primary = _apply_common_filters(primary, cr.rows, params=tgt["params"])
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
        evaluator = _STRATEGY_EVALUATORS.get(strategy_type)
        if evaluator is None:
            return SignalResult(
                symbol=symbol, signal="HOLD", strategy_name=strategy_name,
                message=f"Unknown strategy type: {strategy_type}",
            )

        count = _estimate_candle_count(strategy_type, params)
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
            if k not in _COMMON_FILTER_PARAM_KEYS and k not in ("qty", "ktype")
        }
        try:
            primary = evaluator(
                symbol=symbol,
                candles=candle_result.rows,
                strategy_name=strategy_name,
                **evaluator_params,
            )
        except TypeError:
            closes = _extract(candle_result.rows, "close")
            primary = evaluator(
                symbol=symbol,
                prices=closes,
                strategy_name=strategy_name,
                **evaluator_params,
            )
        return _apply_common_filters(primary, candle_result.rows, params=params)
