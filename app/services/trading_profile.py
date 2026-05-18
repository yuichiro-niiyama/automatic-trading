"""取引プロファイル。モード依存の設定を集約する不変値オブジェクト。"""

from dataclasses import dataclass, field
from typing import Any

from app.core.config import Settings
from app.services.moomoo_client import MoomooClient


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
        return self.trading_mode == "live"

    @classmethod
    def create(
        cls,
        client: MoomooClient,
        settings: Settings,
        db_system: Any | None = None,
    ) -> "TradingProfile":
        """DB(system_settings) > 環境別.env > 共通.env > デフォルト の優先順位で解決する。

        Args:
            client: moomoo SDK ラッパー。
            settings: アプリケーション設定。
            db_system: SystemSetting ORM オブジェクト（None の場合は .env のみ）。
        """
        sdk = client.sdk

        # --- trading_mode ---
        db_mode = getattr(db_system, "trading_mode", None) if db_system else None
        trading_mode = (db_mode or settings.moomoo_trading_env or "paper").lower()
        trading_mode = "live" if trading_mode in {"live", "real"} else "paper"

        # --- trade_env ---
        trade_env = sdk.TrdEnv.REAL if trading_mode == "live" else sdk.TrdEnv.SIMULATE

        # --- security_firm ---
        db_firm = str(getattr(db_system, "security_firm", "") or "").strip() if db_system else ""
        if db_firm:
            firm_str = db_firm.upper()
        else:
            if trading_mode == "live":
                firm_str = (settings.moomoo_security_firm_live or "").strip().upper()
            else:
                firm_str = (settings.moomoo_security_firm_paper or "").strip().upper()
            if not firm_str:
                firm_str = (settings.moomoo_security_firm or "").strip().upper()
        if firm_str:
            security_firm = getattr(sdk.SecurityFirm, firm_str, sdk.SecurityFirm.FUTUINC)
        else:
            security_firm = sdk.SecurityFirm.FUTUINC
            firm_str = "FUTUINC"

        # --- market ---
        db_market = str(getattr(db_system, "market", "") or "").strip() if db_system else ""
        if db_market:
            market_str = db_market.upper()
        else:
            market_str = (settings.moomoo_market or "US").strip().upper()
        market = getattr(sdk.TrdMarket, market_str, sdk.TrdMarket.US)

        # --- currency ---
        db_currency = str(getattr(db_system, "currency", "") or "").strip() if db_system else ""
        if db_currency:
            currency_str = db_currency.upper()
        else:
            if trading_mode == "live":
                currency_str = (settings.moomoo_currency_live or "").strip().upper()
            else:
                currency_str = (settings.moomoo_currency_paper or "").strip().upper()
            if not currency_str:
                currency_str = "JPY" if firm_str == "FUTUJP" else "USD"
        if hasattr(sdk, "Currency") and hasattr(sdk.Currency, currency_str):
            currency = getattr(sdk.Currency, currency_str)
        else:
            currency = currency_str

        # --- allowed_order_types ---
        db_types = str(getattr(db_system, "allowed_order_types", "") or "").strip() if db_system else ""
        if db_types:
            types_str = db_types
        else:
            if trading_mode == "live":
                types_str = (settings.moomoo_allowed_order_types_live or "").strip()
            else:
                types_str = (settings.moomoo_allowed_order_types_paper or "").strip()
            if not types_str:
                types_str = settings.moomoo_allowed_order_types or "NORMAL,MARKET"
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
