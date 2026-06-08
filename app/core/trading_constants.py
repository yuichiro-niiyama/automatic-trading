"""取引ループ・リスク・バリデーションで共有する定数。"""

from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

ET = ZoneInfo("America/New_York")

# 取引ループ
DEFAULT_CYCLE_INTERVAL_SEC = 10
AUTO_SCHEDULE_INTERVAL_SEC = 30

# リスク
RISK_REJECTED_COOLDOWN_SEC = 120
RISK_CLOSE_PRICE_DIFF_RATIO = 0.002

# バリデーション
MAX_POSITION_PCT = 0.30

# 損切後の同一銘柄再エントリー抑制（分）
# 5万円デイトレ:  revenge trade 回避。45分≈9本(5分足)で局面が変わるまで待つプロ定石。
ENTRY_COOLDOWN_AFTER_STOP_LOSS_MIN = 45

# 5万円デイトレ向けリスク設計の参考（実運用値は bot_settings / strategy_configs の DB、単位は USD）
# 損益比 1:1.5・1銘柄集中・ナンピン禁止は小額口座のプロ定石。
RECOMMENDED_BASE_CAPITAL_USD = 320  # 旧 5万円相当（移行スクリプト参照）
RECOMMENDED_STOP_LOSS_PCT = 1.0
RECOMMENDED_TAKE_PROFIT_PCT = 1.5
RECOMMENDED_MAX_DAILY_LOSS_USD = 10.0  # 旧 1,500円相当
RECOMMENDED_MAX_POSITIONS = 1
RECOMMENDED_MAX_CAPITAL_PER_SYMBOL_PCT = 30.0

# 分析集計: 決済イベントに戦略名が無い場合の表示ラベル
EXIT_STRATEGY_FALLBACK_LABEL = "リスク決済（損切・利確）"

# system_settings 未設定時の TradingProfile デフォルト（paper/live 別）
DEFAULT_TRADING_MODE = "paper"
DEFAULT_MARKET = "US"
DEFAULT_ALLOWED_ORDER_TYPES = "NORMAL,MARKET"
DEFAULT_SECURITY_FIRM_BY_MODE: dict[str, str] = {
    "paper": "FUTUINC",
    "live": "FUTUJP",
}

# 米国株セッション（ET, 分単位）
US_RTH_OPEN_MIN = 9 * 60 + 30
US_RTH_CLOSE_MIN = 16 * 60
US_ETH_PRE_OPEN_MIN = 4 * 60
US_ETH_PRE_CLOSE_MIN = 9 * 60 + 30
US_ETH_AFTER_OPEN_MIN = 16 * 60
US_ETH_AFTER_CLOSE_MIN = 20 * 60
US_MARKET_DAY_START_HOUR = 4

# Broker キャッシュ TTL（秒）
BROKER_POSITIONS_CACHE_TTL_SEC = 1.0
BROKER_ACCOUNT_CACHE_TTL_SEC = 2.0
BROKER_POSITIONS_NON_EMPTY_FALLBACK_TTL_SEC = 8.0
BROKER_ACCOUNT_ID_CACHE_TTL_SEC = 300.0
BROKER_ORDERS_TODAY_CACHE_TTL_SEC = 1.0
BROKER_ORDERS_HISTORY_CACHE_TTL_SEC = 10.0
BROKER_CURRENT_PRICE_CACHE_TTL_SEC = 3.0
BROKER_OPEND_CONNECT_TIMEOUT_SEC = 3

# moomoo order_status → 内部ステータス
MOOMOO_ORDER_STATUS_MAP: dict[str, str] = {
    "SUBMITTED": "PENDING",
    "SUBMITTING": "PENDING",
    "WAITING_SUBMIT": "PENDING",
    "UNSUBMITTED": "PENDING",
    "FILLED_ALL": "FILLED",
    "FILLED_PART": "PARTIAL",
    "CANCELLED_ALL": "CANCELED",
    "CANCELLED_PART": "CANCELED",
    "CANCELLING_ALL": "CANCELED",
    "CANCELLING_PART": "CANCELED",
    "FILL_CANCELLED": "FILLED",
    "FAILED": "REJECTED",
    "SUBMIT_FAILED": "REJECTED",
    "TIMEOUT": "REJECTED",
    "DISABLED": "CANCELED",
    "DELETED": "CANCELED",
}

OPEN_ORDER_STATUSES = frozenset({"PENDING", "PARTIAL"})


class USMarketSession:
    """米国株の RTH/ETH と取引日（ET 4:00 区切り）判定。"""

    @staticmethod
    def now_et() -> datetime:
        """現在時刻を ET で返す。"""
        return datetime.now(timezone.utc).astimezone(ET)

    @classmethod
    def is_weekday(cls) -> bool:
        """平日かどうか。"""
        return cls.now_et().weekday() < 5

    @classmethod
    def minutes_since_midnight(cls) -> int:
        """ET 基準の 0:00 からの経過分。"""
        et = cls.now_et()
        return et.hour * 60 + et.minute

    @classmethod
    def is_rth(cls) -> bool:
        """通常取引時間（RTH）か。"""
        if not cls.is_weekday():
            return False
        total = cls.minutes_since_midnight()
        return US_RTH_OPEN_MIN <= total < US_RTH_CLOSE_MIN

    @classmethod
    def is_eth(cls) -> bool:
        """拡張取引時間（ETH）か。"""
        if not cls.is_weekday():
            return False
        total = cls.minutes_since_midnight()
        in_pre = US_ETH_PRE_OPEN_MIN <= total < US_ETH_PRE_CLOSE_MIN
        in_after = US_ETH_AFTER_OPEN_MIN <= total < US_ETH_AFTER_CLOSE_MIN
        return in_pre or in_after

    @classmethod
    def market_day_start(cls, offset_hours: int = 0) -> datetime:
        """取引日開始（ET 4:00）を UTC で返す。

        Args:
            offset_hours: ET オフセット調整（DST 用。既定 0）。

        Returns:
            取引日開始の UTC datetime。
        """
        et = cls.now_et()
        start_et = et.replace(
            hour=US_MARKET_DAY_START_HOUR, minute=0, second=0, microsecond=0,
        )
        if et < start_et:
            start_et -= timedelta(days=1)
        return (start_et + timedelta(hours=offset_hours)).replace(tzinfo=timezone.utc)

    @classmethod
    def market_day_bounds(cls, target: date, offset_hours: int = 0) -> tuple[datetime, datetime]:
        """指定取引日の [開始, 終了) を UTC で返す。

        Args:
            target: ET 基準の取引日。
            offset_hours: ET オフセット調整。

        Returns:
            (day_start_utc, day_end_utc)。
        """
        start_et = datetime(
            target.year, target.month, target.day,
            US_MARKET_DAY_START_HOUR, 0, 0,
            tzinfo=ET,
        )
        end_et = start_et + timedelta(days=1)
        start_utc = (start_et + timedelta(hours=offset_hours)).astimezone(timezone.utc)
        end_utc = (end_et + timedelta(hours=offset_hours)).astimezone(timezone.utc)
        return start_utc, end_utc
