"""共通フィルタと OHLCV ヘルパ。"""

from __future__ import annotations

import logging
from datetime import datetime
from typing import Optional, Any

from app.schemas.signal import SignalResult
from app.strategies.indicators import compute_atr, compute_ema

logger = logging.getLogger(__name__)

# 共通フィルタ専用のパラメータキー。evaluator 関数には渡さない。
COMMON_FILTER_PARAM_KEYS: frozenset[str] = frozenset(
    {"volume_multiplier", "max_atr_pct", "trend_window"}
)


def _f(value: Any) -> Optional[float]:
    """安全に float 化する（None や不正値で None を返す）。

    Args:
        value: 変換対象（数値・文字列・None）。

    Returns:
        変換成功時は float。None や変換不能時は None。
    """
    if value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def extract(candles: list[dict], key: str) -> list[float]:
    """指定キーの値を float として抽出する。欠損行はスキップ。

    Args:
        candles: ローソク足データ。
        key: 抽出するフィールド名（"close" 等）。

    Returns:
        有効な float 値のリスト（時系列順）。
    """
    out: list[float] = []
    for c in candles:
        v = _f(c.get(key))
        if v is not None:
            out.append(v)
    return out


def last_close(candles: list[dict]) -> Optional[float]:
    """最新足の終値を返す（取得不可なら None）。

    Args:
        candles: ローソク足データ。

    Returns:
        最新足の終値。データなし・不正値時は None。
    """
    if not candles:
        return None
    return _f(candles[-1].get("close"))


def today_intraday_candles(candles: list[dict], now_et: Optional[datetime] = None) -> list[dict]:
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
    def _parse(ts: str) -> Optional[datetime]:
        """ISO 形式の時刻文字列を datetime に変換する。"""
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
    # 同一取引日の足だけを収集（time_key 欠損行はスキップ）
    for c in candles:
        ts = c.get("time_key") or c.get("update_time")
        dt = _parse(str(ts) if ts else "")
        if dt is None:
            continue
        if dt.date() == target_date:
            out.append(c)
    return out or list(candles)


def passes_volume_filter(candles: list[dict], multiplier: float = 1.0, lookback: int = 20) -> bool:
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
    intraday = today_intraday_candles(candles)
    # 当日足が少ない場合は全足にフォールバックする。
    target = intraday if len(intraday) >= 3 else candles
    volumes = extract(target, "volume")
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


def passes_atr_filter(candles: list[dict], max_atr_pct: float = 3.0, window: int = 14) -> bool:
    """ATR% が上限以下か判定する（ボラ過大を除外）。

    Args:
        candles: ローソク足データ。
        max_atr_pct: ATR% の上限（既定 3.0%）。
        window: ATR 期間。

    Returns:
        条件を満たす場合 True。データ不足の場合は False。
    """
    highs = extract(candles, "high")
    lows = extract(candles, "low")
    closes = extract(candles, "close")
    atr = compute_atr(highs, lows, closes, window)
    if atr is None or not closes or closes[-1] <= 0:
        return False
    # ATR を終値で正規化してボラ%を算出
    atr_pct = atr / closes[-1] * 100.0
    return atr_pct <= max_atr_pct


def passes_trend_filter(candles: list[dict], signal: str, window: int = 50) -> bool:
    """同足 EMA トレンドと売買方向が一致するか判定する。

    BUY なら最新終値 > EMA、SELL なら最新終値 < EMA を要求する。

    Args:
        candles: ローソク足データ。
        signal: BUY / SELL。
        window: EMA の期間（既定 50）。

    Returns:
        条件を満たす場合 True。
    """
    closes = extract(candles, "close")
    ema = compute_ema(closes, window)
    if ema is None or not closes:
        return False
    last = closes[-1]
    # BUY は終値が EMA 上、SELL は EMA 下を要求
    if signal == "BUY":
        return last > ema
    if signal == "SELL":
        return last < ema
    return True


def apply_common_filters(
    result: SignalResult,
    candles: list[dict],
    params: Optional[dict] = None,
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
    # HOLD はフィルタ対象外（そのまま返す）
    if result.signal not in ("BUY", "SELL"):
        return result

    p = params or {}
    volume_multiplier = float(p.get("volume_multiplier", 1.0))
    max_atr_pct = float(p.get("max_atr_pct", 3.0))
    trend_window = int(p.get("trend_window", 50))

    if volume_multiplier > 0 and not passes_volume_filter(candles, multiplier=volume_multiplier):
        msg = f"{result.message} | Filtered: low volume."
        logger.info("Signal for %s filtered: %s", result.symbol, msg)
        return result.model_copy(update={
            "signal": "HOLD",
            "score": 0.0,
            "message": msg,
            "filtered_signal": result.signal,
        })

    if max_atr_pct > 0 and not passes_atr_filter(candles, max_atr_pct=max_atr_pct):
        msg = f"{result.message} | Filtered: ATR too high."
        logger.info("Signal for %s filtered: %s", result.symbol, msg)
        return result.model_copy(update={
            "signal": "HOLD",
            "score": 0.0,
            "message": msg,
            "filtered_signal": result.signal,
        })

    if trend_window > 0 and not passes_trend_filter(candles, result.signal, window=trend_window):
        msg = f"{result.message} | Filtered: trend mismatch."
        logger.info("Signal for %s filtered: %s", result.symbol, msg)
        return result.model_copy(update={
            "signal": "HOLD",
            "score": 0.0,
            "message": msg,
            "filtered_signal": result.signal,
        })

    return result
