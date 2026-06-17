"""取引分析の共有定数と期間解決。"""

from datetime import datetime, timedelta, timezone
from typing import Literal, Optional

from app.core.trading_constants import USMarketSession

EXIT_EVENT_TYPES = (
    "STOP_LOSS_TRIGGERED",
    "TAKE_PROFIT_TRIGGERED",
    "SESSION_CLOSE_TRIGGERED",
)
EXIT_KIND_LABELS = {
    "STOP_LOSS_TRIGGERED": "損切",
    "TAKE_PROFIT_TRIGGERED": "利確",
    "SESSION_CLOSE_TRIGGERED": "終場決済",
    "STRATEGY_EXIT_TRIGGERED": "戦略決済",
    "ORDER_FILLED": "戦略決済",
}
UNMATCHED_ENTRY_EXPLANATION = (
    "建玉注文IDに対応する決済イベントが記録されていません。"
    "二重エントリーやログ欠落が疑われます。"
)
TRIP_EXIT_FIELD: dict[str, str] = {
    "STOP_LOSS_TRIGGERED": "stop_loss",
    "TAKE_PROFIT_TRIGGERED": "take_profit",
    "SESSION_CLOSE_TRIGGERED": "session_close",
    "ORDER_FILLED": "strategy_exit",
    "STRATEGY_EXIT_TRIGGERED": "strategy_exit",
}
ORDER_EVENT_TYPES = ("ORDER_CREATED", "ORDER_FILLED", "ORDER_REJECTED")
SIGNAL_EVENT_TYPES = ("SIGNAL_BUY", "SIGNAL_SELL", "SIGNAL_FILTERED")

PeriodKey = Literal["today", "7d", "30d"]

PERIOD_LABELS: dict[PeriodKey, str] = {
    "today": "今日（米国取引日）",
    "7d": "過去7日",
    "30d": "過去30日",
}


def resolve_period_since(
    period: Optional[PeriodKey] = None, *, days: Optional[int] = None,
) -> tuple[datetime, PeriodKey, str]:
    """集計期間の開始時刻・キー・表示ラベルを返す。

    Args:
        period: 固定期間キー。None のとき days で可変日数。
        days: period 未指定時の日数（最小 1、デフォルト 30）。

    Returns:
        (since_utc, period_key, period_label) のタプル。
    """
    if period == "today":
        # 米国取引日の開始（ET 4:00）を since とする
        return USMarketSession.market_day_start(), "today", PERIOD_LABELS["today"]
    if period == "7d":
        return datetime.now(timezone.utc) - timedelta(days=7), "7d", PERIOD_LABELS["7d"]
    if period == "30d":
        return datetime.now(timezone.utc) - timedelta(days=30), "30d", PERIOD_LABELS["30d"]
    # 可変日数: 7 日以下は 7d キー、それ以外は 30d 相当としてラベル生成
    d = max(days or 30, 1)
    key: PeriodKey = "7d" if d <= 7 else "30d"
    return datetime.now(timezone.utc) - timedelta(days=d), key, f"過去{d}日"
