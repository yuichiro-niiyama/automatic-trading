from types import SimpleNamespace

from app.core.config import Settings
from app.services.moomoo_client import MoomooClient
from app.services.trading_profile import TradingProfile


class _DummySdk:
    class TrdEnv:
        REAL = "REAL"
        SIMULATE = "SIMULATE"

    class SecurityFirm:
        FUTUINC = "FUTUINC"
        FUTUJP = "FUTUJP"

    class TrdMarket:
        US = "US"

    class Currency:
        USD = "USD"
        JPY = "JPY"


def test_trading_profile_uses_db_over_defaults() -> None:
    """DB に値がある場合はデフォルトより DB を優先する。"""
    settings = Settings(_env_file=None)
    db_system = SimpleNamespace(
        trading_mode="live",
        security_firm="FUTUINC",
        market="US",
        currency="USD",
        allowed_order_types="NORMAL",
    )
    client = MoomooClient("127.0.0.1", 11111, sdk=_DummySdk)  # type: ignore[arg-type]
    profile = TradingProfile.create(client, settings, db_system=db_system)

    assert profile.trading_mode == "live"
    assert profile.security_firm_str == "FUTUINC"
    assert profile.allowed_order_types == ["NORMAL"]


def test_trading_profile_defaults_for_live_when_db_empty() -> None:
    """DB 未設定時は live 向けコードデフォルト（FUTUJP 等）を使う。"""
    settings = Settings(_env_file=None)
    db_system = SimpleNamespace(
        trading_mode="live",
        security_firm="",
        market="",
        currency="",
        allowed_order_types="",
    )
    client = MoomooClient("127.0.0.1", 11111, sdk=_DummySdk)  # type: ignore[arg-type]
    profile = TradingProfile.create(client, settings, db_system=db_system)

    assert profile.trading_mode == "live"
    assert profile.security_firm_str == "FUTUJP"
    assert profile.currency_str == "JPY"


def test_trading_profile_defaults_for_paper_when_no_db() -> None:
    """DB 行なしの場合は paper デフォルト。"""
    settings = Settings(_env_file=None)
    client = MoomooClient("127.0.0.1", 11111, sdk=_DummySdk)  # type: ignore[arg-type]
    profile = TradingProfile.create(client, settings, db_system=None)

    assert profile.trading_mode == "paper"
    assert profile.security_firm_str == "FUTUINC"
    assert profile.market_str == "US"
