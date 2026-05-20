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


def test_trading_profile_prefers_live_env_over_db_security_firm() -> None:
    """live モードでは MOOMOO_SECURITY_FIRM_LIVE が DB 値より優先される。"""
    settings = Settings(
        _env_file=None,
        MOOMOO_SECURITY_FIRM="FUTUINC",
        MOOMOO_SECURITY_FIRM_LIVE="FUTUJP",
    )
    db_system = SimpleNamespace(
        trading_mode="live",
        security_firm="FUTUINC",
        market="",
        currency="",
        allowed_order_types="",
    )
    client = MoomooClient("127.0.0.1", 11111, sdk=_DummySdk)  # type: ignore[arg-type]
    profile = TradingProfile.create(client, settings, db_system=db_system)

    assert profile.trading_mode == "live"
    assert profile.security_firm_str == "FUTUJP"
    assert profile.currency_str == "JPY"


def test_trading_profile_uses_paper_env_when_mode_is_paper() -> None:
    """paper モードでは MOOMOO_SECURITY_FIRM_PAPER が使われる。"""
    settings = Settings(
        _env_file=None,
        MOOMOO_SECURITY_FIRM="FUTUINC",
        MOOMOO_SECURITY_FIRM_PAPER="FUTUJP",
        MOOMOO_SECURITY_FIRM_LIVE="FUTUINC",
    )
    db_system = SimpleNamespace(
        trading_mode="paper",
        security_firm="FUTUINC",
        market="",
        currency="",
        allowed_order_types="",
    )
    client = MoomooClient("127.0.0.1", 11111, sdk=_DummySdk)  # type: ignore[arg-type]
    profile = TradingProfile.create(client, settings, db_system=db_system)

    assert profile.trading_mode == "paper"
    assert profile.security_firm_str == "FUTUJP"
