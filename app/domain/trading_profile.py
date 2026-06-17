from __future__ import annotations

"""取引プロファイル。モード依存の設定を集約する不変値オブジェクト。"""

from dataclasses import dataclass, field
from typing import Optional, Any

from app.core.config import Settings
from app.core.trading_constants import (
    DEFAULT_ALLOWED_ORDER_TYPES,
    DEFAULT_MARKET,
    DEFAULT_SECURITY_FIRM_BY_MODE,
    DEFAULT_TRADING_MODE,
)
from app.clients.moomoo_client import MoomooClient


@dataclass(frozen=True)
class TradingProfile:
    """取引モードに応じた全設定を集約する不変値オブジェクト。

    trading_mode, trade_env, security_firm, market, currency,
    allowed_order_types を保持し、BrokerService はこのプロファイルを
    参照するだけで paper/live の分岐が不要になる。
    _str 接尾辞のフィールドはレスポンス表示用の文字列表現。
    """

    trading_mode: str  # "paper" | "live"
    trade_env: Any  # TrdEnv.REAL | TrdEnv.SIMULATE
    security_firm: Any  # SecurityFirm.FUTUJP | FUTUINC
    market: Any  # TrdMarket.US | JP
    currency: Any  # Currency.JPY | USD
    allowed_order_types: list[str]  # ["NORMAL", "MARKET"]
    security_firm_str: str = field(default="", compare=False)  # "FUTUJP"
    market_str: str = field(default="US", compare=False)  # "US"
    currency_str: str = field(default="USD", compare=False)  # "JPY"

    @property
    def is_live(self) -> bool:
        """本番（live）モードかどうかを返す。

        Returns:
            trading_mode が "live" の場合 True。
        """
        return self.trading_mode == "live"

    @staticmethod
    def _db_field(db_system: Optional[Any], name: str) -> str:
        """system_settings の文字列フィールドを返す。未設定時は空文字。

        Args:
            db_system: SystemSetting ORM。None の場合は未設定扱い。
            name: 取得する属性名。

        Returns:
            トリム済みの文字列値。未設定時は空文字。
        """
        if db_system is None:
            return ""
        return str(getattr(db_system, name, "") or "").strip()

    @classmethod
    def create(
        cls,
        client: MoomooClient,
        settings: Settings,
        db_system: Optional[Any] = None,
    ) -> "TradingProfile":
        """接続設定を解決する。

        優先順位: DB(system_settings) > コード内デフォルト。
        .env には OpenD 接続情報のみ保持し、取引設定は DB で管理する。

        Args:
            client: moomoo SDK ラッパー。
            settings: アプリケーション設定（OpenD host/port 用）。
            db_system: SystemSetting ORM。None の場合はデフォルトのみで解決。

        Returns:
            解決済みの TradingProfile インスタンス。
        """
        _ = settings  # OpenD 接続は BrokerFactory 側で利用。将来拡張用に受け取る。
        sdk = client.sdk

        # trading_mode: DB > DEFAULT_TRADING_MODE。live/real を live に正規化
        db_mode = cls._db_field(db_system, "trading_mode")
        trading_mode = db_mode.lower() if db_mode else DEFAULT_TRADING_MODE
        trading_mode = "live" if trading_mode in {"live", "real"} else "paper"

        trade_env = sdk.TrdEnv.REAL if trading_mode == "live" else sdk.TrdEnv.SIMULATE

        # security_firm: DB > モード別デフォルト > SDK enum
        db_firm = cls._db_field(db_system, "security_firm").upper()
        firm_str = db_firm or DEFAULT_SECURITY_FIRM_BY_MODE.get(trading_mode, "FUTUINC")
        security_firm = getattr(sdk.SecurityFirm, firm_str, sdk.SecurityFirm.FUTUINC)

        # market: DB > DEFAULT_MARKET > SDK enum
        db_market = cls._db_field(db_system, "market").upper()
        market_str = db_market or DEFAULT_MARKET
        market = getattr(sdk.TrdMarket, market_str, sdk.TrdMarket.US)

        # currency: DB > 証券会社に応じたデフォルト（FUTUJP=JPY, 他=USD）
        db_currency = cls._db_field(db_system, "currency").upper()
        currency_str = db_currency or ("JPY" if firm_str == "FUTUJP" else "USD")
        if hasattr(sdk, "Currency") and hasattr(sdk.Currency, currency_str):
            currency = getattr(sdk.Currency, currency_str)
        else:
            currency = currency_str

        # allowed_order_types: DB > カンマ区切りデフォルト
        db_types = cls._db_field(db_system, "allowed_order_types")
        types_str = db_types or DEFAULT_ALLOWED_ORDER_TYPES
        allowed = [t.strip().upper() for t in types_str.split(",") if t.strip()] or ["NORMAL"]

        return cls(
            trading_mode=trading_mode,
            trade_env=trade_env,
            security_firm=security_firm,
            market=market,
            currency=currency,
            allowed_order_types=allowed,
            security_firm_str=firm_str,
            market_str=market_str,
            currency_str=currency_str,
        )
