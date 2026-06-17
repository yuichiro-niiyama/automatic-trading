"""ボリンジャースクイーズ・ブレイクアウト戦略 evaluator。"""

from __future__ import annotations

from app.schemas.signal import SignalResult
from app.strategies.filters import extract
from app.strategies.indicators import compute_bollinger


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
    closes = extract(candles, "close")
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
    # バンド幅が拡大中かつスクイーズ状態からのブレイクを判定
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
