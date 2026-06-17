from typing import Optional

from types import SimpleNamespace

from app.core.config import Settings
from app.infrastructure.cache import market_data_cache
from app.services.broker.service import BrokerService
from app.clients.moomoo_client import MoomooClient

# Helper to create a BrokerService with mock SDK for tests
def _make_broker(settings, sdk=None, trading_mode=None, db_system=None):
    client = MoomooClient(settings.moomoo_opend_host, settings.moomoo_opend_port, sdk=sdk)
    if db_system is None and trading_mode:
        db_system = SimpleNamespace(
            trading_mode=trading_mode,
            security_firm="",
            market="",
            currency="",
            allowed_order_types="",
        )
    from app.domain.trading_profile import TradingProfile
    profile = TradingProfile.create(client, settings, db_system=db_system)
    return BrokerService(client, profile)


class DummyConnection:
    def __enter__(self) -> "DummyConnection":
        return self

    def __exit__(self, *_args: object) -> None:
        return None


def test_broker_service_returns_ok_when_opend_is_reachable(monkeypatch) -> None:
    def fake_create_connection(_address: tuple[str, int], timeout: int) -> DummyConnection:
        assert timeout == 3
        return DummyConnection()

    monkeypatch.setattr("app.services.broker.connection.socket.create_connection", fake_create_connection)

    settings = Settings(
        _env_file=None,
        MOOMOO_OPEND_HOST="127.0.0.1",
        MOOMOO_OPEND_PORT=11111,
    )
    result = _make_broker(settings).check_opend_status()

    assert result.status == "ok"
    assert result.host == "127.0.0.1"
    assert result.port == 11111
    assert result.trading_env == "paper"
    assert result.market == "US"


def test_broker_service_returns_error_when_opend_is_not_reachable(monkeypatch) -> None:
    def fake_create_connection(_address: tuple[str, int], timeout: int) -> None:
        assert timeout == 3
        raise OSError("connection refused")

    monkeypatch.setattr("app.services.broker.connection.socket.create_connection", fake_create_connection)

    settings = Settings(_env_file=None, MOOMOO_OPEND_HOST="127.0.0.1", MOOMOO_OPEND_PORT=11111)
    result = _make_broker(settings).check_opend_status()

    assert result.status == "error"
    assert "connection refused" in result.message


class DummyQuoteContext:
    def __init__(self, host: str, port: int) -> None:
        self.host = host
        self.port = port
        self.closed = False

    def get_global_state(self) -> tuple[int, dict[str, object]]:
        return (
            0,
            {
                "qot_logined": True,
                "trd_logined": False,
                "server_ver": "100",
                "program_status_type": "READY",
            },
        )

    def get_market_snapshot(self, symbols: list[str]) -> tuple[int, list[dict[str, object]]]:
        return 0, [{"code": symbols[0], "last_price": 123.45}]

    def subscribe(self, symbols: list[str], sub_types: list[str], subscribe_push: bool = False) -> tuple[int, object]:
        return 0, None

    def get_cur_kline(
        self, code: str, num: int, ktype: str, autype: str,
    ) -> tuple[int, list[dict[str, object]]]:
        assert code == "US.AAPL"
        assert ktype == "K_1M"
        assert num == 2
        return 0, [{"code": "US.AAPL", "time_key": "2026-05-01 20:30:00", "close": 271.35}]

    def request_history_kline(
        self, code: str, ktype: str, max_count: int, extended_time: bool
    ) -> tuple[int, list[dict[str, object]], None]:
        assert code == "US.AAPL"
        assert ktype == "K_DAY"
        assert max_count == 2
        assert extended_time is True
        return 0, [{"code": "US.AAPL", "time_key": "2026-05-01 20:30:00", "close": 271.35}], None

    def close(self) -> None:
        self.closed = True


class DummySdk:
    class TrdEnv:
        REAL = "REAL"
        SIMULATE = "SIMULATE"

    class TrdMarket:
        US = "US"

    class TrdSide:
        BUY = "BUY"
        SELL = "SELL"

    class SecurityFirm:
        FUTUINC = "FUTUINC"
        FUTUJP = "FUTUJP"

    class Currency:
        JPY = "JPY"
        USD = "USD"
        HKD = "HKD"

    class KLType:
        K_1M = "K_1M"
        K_DAY = "K_DAY"

    class SubType:
        K_1M = "K_1M"
        K_DAY = "K_DAY"

    class AuType:
        QFQ = "QFQ"
        NONE = "NONE"

    class OrderType:
        NORMAL = "NORMAL"
        MARKET = "MARKET"

    class Session:
        ALL = "ALL"
        RTH = "RTH"
        ETH = "ETH"
        NONE = "NONE"
        OVERNIGHT = "OVERNIGHT"

    class ModifyOrderOp:
        CANCEL = "CANCEL"

    RET_OK = 0
    OpenQuoteContext = DummyQuoteContext
    OpenSecTradeContext = None


class DummyTradeContext:
    def __init__(self, filter_trdmarket: str, host: str, port: int, security_firm: str) -> None:
        self.filter_trdmarket = filter_trdmarket
        self.host = host
        self.port = port
        self.security_firm = security_firm
        self.closed = False

    def get_acc_list(self) -> tuple[int, list[dict[str, object]]]:
        return 0, [{"acc_id": 1, "trd_env": "SIMULATE", "trdmarket_auth": ["US"], "acc_type": "MARGIN"}]

    def accinfo_query(
        self,
        trd_env: str,
        refresh_cache: bool = False,
        acc_id: int = 0,
        acc_index: int = 0,
        currency: Optional[str] = None,
    ) -> tuple[int, list[dict[str, object]]]:
        assert trd_env == "SIMULATE"
        return 0, [{"power": 100000.0, "cash": 100000.0}]

    def position_list_query(
        self,
        position_market: str,
        trd_env: str,
        refresh_cache: bool = False,
        acc_id: int = 0,
        acc_index: int = 0,
    ) -> tuple[int, list[dict[str, object]]]:
        assert position_market == "US"
        assert trd_env == "SIMULATE"
        return 0, [{"code": "US.AAPL", "qty": 10}]

    def order_list_query(
        self,
        order_market: str,
        trd_env: str,
        refresh_cache: bool = False,
        acc_id: int = 0,
        acc_index: int = 0,
    ) -> tuple[int, list[dict[str, object]]]:
        assert order_market == "US"
        assert trd_env == "SIMULATE"
        return 0, [{"order_id": "1", "code": "US.AAPL", "order_status": "SUBMITTED"}]

    def history_order_list_query(
        self,
        order_market: str,
        trd_env: str,
        refresh_cache: bool = False,
        acc_id: int = 0,
        acc_index: int = 0,
    ) -> tuple[int, list[dict[str, object]]]:
        assert order_market == "US"
        assert trd_env == "SIMULATE"
        return 0, [{"order_id": "2", "code": "US.MSFT", "order_status": "FILLED_ALL"}]

    def deal_list_query(
        self,
        deal_market: str,
        trd_env: str,
        refresh_cache: bool = False,
        acc_id: int = 0,
        acc_index: int = 0,
    ) -> tuple[int, list[dict[str, object]]]:
        assert deal_market == "US"
        assert trd_env == "SIMULATE"
        return 0, [{"deal_id": "1", "order_id": "1", "code": "US.AAPL"}]

    def history_deal_list_query(
        self,
        deal_market: str,
        trd_env: str,
        refresh_cache: bool = False,
        acc_id: int = 0,
        acc_index: int = 0,
    ) -> tuple[int, list[dict[str, object]]]:
        assert deal_market == "US"
        assert trd_env == "SIMULATE"
        return 0, [{"deal_id": "2", "order_id": "2", "code": "US.MSFT"}]

    def close(self) -> None:
        self.closed = True

    def acctradinginfo_query(
        self,
        order_type: str,
        code: str,
        price: float,
        trd_env: str,
        acc_id: int = 0,
        acc_index: int = 0,
    ) -> tuple[int, list[dict[str, object]]]:
        assert order_type == "NORMAL"
        assert code == "US.AAPL"
        assert price == 250.0
        assert trd_env == "SIMULATE"
        return 0, [{"max_cash_and_margin_buy": 1500.0, "max_position_sell": 0.0}]


DummySdk.OpenSecTradeContext = DummyTradeContext


class UnsupportedDealTradeContext(DummyTradeContext):
    def deal_list_query(
        self,
        deal_market: str,
        trd_env: str,
        refresh_cache: bool = False,
        acc_id: int = 0,
        acc_index: int = 0,
    ) -> tuple[int, str]:
        assert deal_market == "US"
        assert trd_env == "SIMULATE"
        return 1, "Paper trading does not support deal data."


class UnsupportedDealSdk(DummySdk):
    OpenSecTradeContext = UnsupportedDealTradeContext


class TimeoutQuoteContext(DummyQuoteContext):
    def get_global_state(self) -> tuple[int, dict[str, object]]:
        raise TimeoutError("timed out")


class TimeoutSdk(DummySdk):
    OpenQuoteContext = TimeoutQuoteContext


class DisconnectedTradeContext(DummyTradeContext):
    def position_list_query(
        self,
        position_market: str,
        trd_env: str,
        refresh_cache: bool = False,
        acc_id: int = 0,
        acc_index: int = 0,
    ) -> tuple[int, list[dict[str, object]]]:
        raise ConnectionResetError(54, "connection reset by peer")


class DisconnectedSdk(DummySdk):
    OpenSecTradeContext = DisconnectedTradeContext


class FlakyPositionTradeContext(DummyTradeContext):
    calls = 0

    def position_list_query(
        self,
        position_market: str,
        trd_env: str,
        refresh_cache: bool = False,
        acc_id: int = 0,
        acc_index: int = 0,
    ) -> tuple[int, list[dict[str, object]]]:
        FlakyPositionTradeContext.calls += 1
        if FlakyPositionTradeContext.calls == 1:
            return 0, [{"code": "US.AAPL", "qty": 10}]
        return 0, []


class FlakyPositionSdk(DummySdk):
    OpenSecTradeContext = FlakyPositionTradeContext


class CountingAccountTradeContext(DummyTradeContext):
    accinfo_calls = 0

    def accinfo_query(
        self,
        trd_env: str,
        refresh_cache: bool = False,
        acc_id: int = 0,
        acc_index: int = 0,
        currency: Optional[str] = None,
    ) -> tuple[int, list[dict[str, object]]]:
        CountingAccountTradeContext.accinfo_calls += 1
        return super().accinfo_query(
            trd_env=trd_env,
            refresh_cache=refresh_cache,
            acc_id=acc_id,
            acc_index=acc_index,
            currency=currency,
        )


class CountingAccountSdk(DummySdk):
    OpenSecTradeContext = CountingAccountTradeContext


class CaptureAccIdTradeContext(DummyTradeContext):
    last_position_acc_id: Optional[int] = None

    def get_acc_list(self) -> tuple[int, list[dict[str, object]]]:
        return 0, [
            {"acc_id": 111, "trd_env": "REAL", "trdmarket_auth": ["US"], "acc_type": "MARGIN"},
            {"acc_id": 222, "trd_env": "SIMULATE", "trdmarket_auth": ["US"], "acc_type": "MARGIN"},
        ]

    def position_list_query(
        self,
        position_market: str,
        trd_env: str,
        refresh_cache: bool = False,
        acc_id: int = 0,
        acc_index: int = 0,
    ) -> tuple[int, list[dict[str, object]]]:
        CaptureAccIdTradeContext.last_position_acc_id = acc_id
        return super().position_list_query(
            position_market=position_market,
            trd_env=trd_env,
            refresh_cache=refresh_cache,
            acc_id=acc_id,
            acc_index=acc_index,
        )


class CaptureAccIdSdk(DummySdk):
    OpenSecTradeContext = CaptureAccIdTradeContext


def test_broker_service_checks_sdk_connection() -> None:
    settings = Settings(_env_file=None, MOOMOO_OPEND_HOST="127.0.0.1", MOOMOO_OPEND_PORT=11111)

    result = _make_broker(settings, sdk=DummySdk).check_sdk_connection()  # type: ignore[arg-type]

    assert result.status == "ok"
    assert result.qot_logined is True
    assert result.trd_logined is False
    assert result.server_version == "100"
    assert result.program_status == "READY"


def test_broker_service_returns_timeout_message_on_sdk_connection() -> None:
    settings = Settings(_env_file=None, MOOMOO_OPEND_HOST="127.0.0.1", MOOMOO_OPEND_PORT=11111)

    result = _make_broker(settings, sdk=TimeoutSdk).check_sdk_connection()  # type: ignore[arg-type]

    assert result.status == "error"
    assert "timeout while waiting for OpenD response" in result.message


def test_broker_service_gets_market_snapshot() -> None:
    settings = Settings(_env_file=None, MOOMOO_OPEND_HOST="127.0.0.1", MOOMOO_OPEND_PORT=11111)

    result = _make_broker(settings, sdk=DummySdk).get_market_snapshot(["US.AAPL"])  # type: ignore[arg-type]

    assert result.status == "ok"
    assert result.symbols == ["US.AAPL"]
    assert result.rows == [{"code": "US.AAPL", "last_price": 123.45}]


def test_broker_service_normalizes_nan_values() -> None:
    settings = Settings(_env_file=None, MOOMOO_OPEND_HOST="127.0.0.1", MOOMOO_OPEND_PORT=11111)
    service = _make_broker(settings, sdk=DummySdk)  # type: ignore[arg-type]

    result = service._normalize_payload({"value": float("nan")})

    assert result == {"value": None}


def test_broker_service_gets_account_information() -> None:
    settings = Settings(_env_file=None, MOOMOO_OPEND_HOST="127.0.0.1", MOOMOO_OPEND_PORT=11111)

    result = _make_broker(settings, sdk=DummySdk).get_account_information()  # type: ignore[arg-type]

    assert result.status == "ok"
    assert result.accounts == [{"acc_id": 1, "trd_env": "SIMULATE", "trdmarket_auth": ["US"], "acc_type": "MARGIN"}]
    assert result.funds == [{"power": 100000.0, "cash": 100000.0}]


def test_broker_service_gets_positions() -> None:
    settings = Settings(_env_file=None, MOOMOO_OPEND_HOST="127.0.0.1", MOOMOO_OPEND_PORT=11111)

    result = _make_broker(settings, sdk=DummySdk).get_positions()  # type: ignore[arg-type]

    assert result.status == "ok"
    assert result.positions == [{"code": "US.AAPL", "qty": 10}]


def test_broker_service_returns_disconnect_message_on_positions() -> None:
    settings = Settings(_env_file=None, MOOMOO_OPEND_HOST="127.0.0.1", MOOMOO_OPEND_PORT=11111)
    market_data_cache.invalidate_prefix("broker:positions:")
    market_data_cache.invalidate_prefix("broker:positions_non_empty:")

    result = _make_broker(settings, sdk=DisconnectedSdk).get_positions()  # type: ignore[arg-type]

    assert result.status == "error"
    assert "OpenD connection was closed or refused" in result.message


def test_broker_service_falls_back_to_recent_non_empty_positions() -> None:
    settings = Settings(_env_file=None, MOOMOO_OPEND_HOST="127.0.0.1", MOOMOO_OPEND_PORT=11111)
    FlakyPositionTradeContext.calls = 0
    market_data_cache.invalidate_prefix("broker:positions:")
    market_data_cache.invalidate_prefix("broker:positions_non_empty:")

    service = _make_broker(settings, sdk=FlakyPositionSdk)  # type: ignore[arg-type]
    service._positions_cache_ttl_sec = 0.0
    service._positions_non_empty_fallback_ttl_sec = 30.0

    first = service.get_positions()
    second = service.get_positions()

    assert first.status == "ok"
    assert first.positions == [{"code": "US.AAPL", "qty": 10}]
    assert second.status == "ok"
    assert second.positions == [{"code": "US.AAPL", "qty": 10}]
    assert "fallback" in second.message


def test_broker_service_caches_account_information_briefly() -> None:
    settings = Settings(_env_file=None, MOOMOO_OPEND_HOST="127.0.0.1", MOOMOO_OPEND_PORT=11111)
    CountingAccountTradeContext.accinfo_calls = 0
    market_data_cache.invalidate_prefix("broker:account:")

    service = _make_broker(settings, sdk=CountingAccountSdk)  # type: ignore[arg-type]
    service._account_cache_ttl_sec = 30.0
    _ = service.get_account_information()
    _ = service.get_account_information()

    assert CountingAccountTradeContext.accinfo_calls == 1


def test_broker_service_resolves_account_id_by_trading_env() -> None:
    settings = Settings(_env_file=None, MOOMOO_OPEND_HOST="127.0.0.1", MOOMOO_OPEND_PORT=11111)
    market_data_cache.invalidate_prefix("broker:account_id:")
    market_data_cache.invalidate_prefix("broker:positions:")
    market_data_cache.invalidate_prefix("broker:positions_non_empty:")
    CaptureAccIdTradeContext.last_position_acc_id = None

    service = _make_broker(settings, sdk=CaptureAccIdSdk)  # type: ignore[arg-type]
    _ = service.get_positions()

    assert CaptureAccIdTradeContext.last_position_acc_id == 222


def test_broker_service_detects_us_margin_paper_eth_support() -> None:
    settings = Settings(_env_file=None)
    service = _make_broker(settings, sdk=DummySdk, trading_mode="paper")  # type: ignore[arg-type]

    supported = service.supports_us_margin_paper_eth(
        accounts=[
            {"trd_env": "SIMULATE", "sim_acc_type": "STOCK_AND_OPTION", "trdmarket_auth": ["US"]},
        ]
    )
    assert supported is True


def test_broker_service_detects_no_eth_support_on_normal_paper_account() -> None:
    settings = Settings(_env_file=None)
    service = _make_broker(settings, sdk=DummySdk, trading_mode="paper")  # type: ignore[arg-type]

    supported = service.supports_us_margin_paper_eth(
        accounts=[
            {"trd_env": "SIMULATE", "sim_acc_type": "STOCK", "trdmarket_auth": ["US"]},
        ]
    )
    assert supported is False


def test_broker_service_gets_orders() -> None:
    settings = Settings(_env_file=None, MOOMOO_OPEND_HOST="127.0.0.1", MOOMOO_OPEND_PORT=11111)

    result = _make_broker(settings, sdk=DummySdk).get_orders()  # type: ignore[arg-type]

    assert result.status == "ok"
    assert result.history is False
    assert result.orders == [{"order_id": "1", "code": "US.AAPL", "order_status": "SUBMITTED"}]


def test_broker_service_gets_history_orders() -> None:
    settings = Settings(_env_file=None, MOOMOO_OPEND_HOST="127.0.0.1", MOOMOO_OPEND_PORT=11111)

    result = _make_broker(settings, sdk=DummySdk).get_orders(history=True)  # type: ignore[arg-type]

    assert result.status == "ok"
    assert result.history is True
    assert result.orders == [{"order_id": "2", "code": "US.MSFT", "order_status": "FILLED_ALL"}]


def test_broker_service_gets_executions() -> None:
    settings = Settings(_env_file=None, MOOMOO_OPEND_HOST="127.0.0.1", MOOMOO_OPEND_PORT=11111)

    result = _make_broker(settings, sdk=DummySdk).get_executions()  # type: ignore[arg-type]

    assert result.status == "ok"
    assert result.history is False
    assert result.executions == [{"deal_id": "1", "order_id": "1", "code": "US.AAPL"}]


def test_broker_service_gets_history_executions() -> None:
    settings = Settings(_env_file=None, MOOMOO_OPEND_HOST="127.0.0.1", MOOMOO_OPEND_PORT=11111)

    result = _make_broker(settings, sdk=DummySdk).get_executions(history=True)  # type: ignore[arg-type]

    assert result.status == "ok"
    assert result.history is True
    assert result.executions == [{"deal_id": "2", "order_id": "2", "code": "US.MSFT"}]


def test_broker_service_treats_unsupported_paper_deals_as_empty_result() -> None:
    settings = Settings(_env_file=None, MOOMOO_OPEND_HOST="127.0.0.1", MOOMOO_OPEND_PORT=11111)

    result = _make_broker(settings, sdk=UnsupportedDealSdk).get_executions()  # type: ignore[arg-type]

    assert result.status == "ok"
    assert result.executions == []
    assert result.message == "Paper trading does not support deal data."


def test_broker_service_gets_permissions_summary() -> None:
    settings = Settings(_env_file=None, MOOMOO_OPEND_HOST="127.0.0.1", MOOMOO_OPEND_PORT=11111)

    result = _make_broker(settings, sdk=DummySdk).get_permissions()  # type: ignore[arg-type]

    assert result.status == "ok"
    assert result.available_markets == ["US"]
    assert result.available_acc_types == ["MARGIN"]
    assert result.account_count == 1


def test_broker_service_gets_capabilities_summary() -> None:
    settings = Settings(_env_file=None, MOOMOO_OPEND_HOST="127.0.0.1", MOOMOO_OPEND_PORT=11111)
    db_system = SimpleNamespace(
        trading_mode="paper",
        security_firm="",
        market="US",
        currency="",
        allowed_order_types="NORMAL",
    )

    result = _make_broker(settings, sdk=DummySdk, db_system=db_system).get_capabilities(  # type: ignore[arg-type]
        symbol="US.AAPL",
        price=250.0,
    )

    assert result.status == "ok"
    assert result.market_supported is True
    assert result.available_markets == ["US"]
    assert result.allowed_order_types == ["NORMAL"]
    assert len(result.order_type_checks) == 1
    assert result.order_type_checks[0].order_type == "NORMAL"
    assert result.order_type_checks[0].supported is True


def test_broker_service_capabilities_reports_unsupported_market() -> None:
    settings = Settings(_env_file=None, MOOMOO_OPEND_HOST="127.0.0.1", MOOMOO_OPEND_PORT=11111)
    db_system = SimpleNamespace(
        trading_mode="paper",
        security_firm="",
        market="HK",
        currency="",
        allowed_order_types="NORMAL",
    )

    result = _make_broker(settings, sdk=DummySdk, db_system=db_system).get_capabilities(  # type: ignore[arg-type]
        symbol="US.AAPL",
        price=250.0,
    )

    assert result.status == "ok"
    assert result.market_supported is False
    assert result.order_type_checks[0].supported is False
    assert "Configured market is not allowed by account permissions" in result.order_type_checks[0].message


def test_broker_service_gets_market_candles() -> None:
    settings = Settings(_env_file=None, MOOMOO_OPEND_HOST="127.0.0.1", MOOMOO_OPEND_PORT=11111)

    result = _make_broker(settings, sdk=DummySdk).get_market_candles(  # type: ignore[arg-type]
        symbol="US.AAPL",
        ktype="K_1M",
        count=2,
    )

    assert result.status == "ok"
    assert result.symbol == "US.AAPL"
    assert result.ktype == "K_1M"
    assert result.count == 2
    assert result.rows == [{"code": "US.AAPL", "time_key": "2026-05-01 20:30:00", "close": 271.35}]
    assert "get_cur_kline" in result.message


def test_broker_service_gets_trading_info() -> None:
    settings = Settings(_env_file=None, MOOMOO_OPEND_HOST="127.0.0.1", MOOMOO_OPEND_PORT=11111)

    result = _make_broker(settings, sdk=DummySdk).get_trading_info(  # type: ignore[arg-type]
        symbol="US.AAPL",
        order_type="NORMAL",
        price=250.0,
    )

    assert result.status == "ok"
    assert result.symbol == "US.AAPL"
    assert result.order_type == "NORMAL"
    assert result.price == 250.0
    assert result.rows == [{"max_cash_and_margin_buy": 1500.0, "max_position_sell": 0.0}]


def test_broker_service_returns_error_for_unsupported_order_type() -> None:
    settings = Settings(_env_file=None, MOOMOO_OPEND_HOST="127.0.0.1", MOOMOO_OPEND_PORT=11111)

    result = _make_broker(settings, sdk=DummySdk).get_trading_info(  # type: ignore[arg-type]
        symbol="US.AAPL",
        order_type="UNKNOWN_TYPE",
        price=250.0,
    )

    assert result.status == "error"
    assert "not allowed by configuration" in result.message


def test_broker_service_checks_order_types() -> None:
    settings = Settings(_env_file=None, MOOMOO_OPEND_HOST="127.0.0.1", MOOMOO_OPEND_PORT=11111)

    result = _make_broker(settings, sdk=DummySdk).check_order_types(  # type: ignore[arg-type]
        symbol="US.AAPL",
        price=250.0,
        order_types=["NORMAL", "UNKNOWN_TYPE"],
    )

    assert result.status == "ok"
    assert len(result.checks) == 2
    assert result.checks[0].order_type == "NORMAL"
    assert result.checks[0].supported is True
    assert result.checks[1].order_type == "UNKNOWN_TYPE"
    assert result.checks[1].supported is False


def test_broker_service_rejects_disallowed_order_type_by_config() -> None:
    settings = Settings(_env_file=None, MOOMOO_OPEND_HOST="127.0.0.1", MOOMOO_OPEND_PORT=11111)
    db_system = SimpleNamespace(
        trading_mode="paper",
        security_firm="",
        market="",
        currency="",
        allowed_order_types="NORMAL",
    )

    result = _make_broker(settings, sdk=DummySdk, db_system=db_system).get_trading_info(  # type: ignore[arg-type]
        symbol="US.AAPL",
        order_type="MARKET",
        price=250.0,
    )

    assert result.status == "error"
    assert "not allowed by configuration" in result.message


def test_broker_service_order_types_default_uses_allowed_list() -> None:
    settings = Settings(_env_file=None, MOOMOO_OPEND_HOST="127.0.0.1", MOOMOO_OPEND_PORT=11111)
    db_system = SimpleNamespace(
        trading_mode="paper",
        security_firm="",
        market="",
        currency="",
        allowed_order_types="NORMAL",
    )

    result = _make_broker(settings, sdk=DummySdk, db_system=db_system).check_order_types(  # type: ignore[arg-type]
        symbol="US.AAPL",
        price=250.0,
    )

    assert result.allowed_order_types == ["NORMAL"]
    assert len(result.checks) == 1
    assert result.checks[0].order_type == "NORMAL"
    assert result.checks[0].supported is True


def test_broker_service_uses_paper_specific_allowed_order_types() -> None:
    settings = Settings(_env_file=None)
    db_system = SimpleNamespace(
        trading_mode="paper",
        security_firm="",
        market="",
        currency="",
        allowed_order_types="NORMAL",
    )

    service = _make_broker(settings, sdk=DummySdk, db_system=db_system)  # type: ignore[arg-type]
    assert service.profile.allowed_order_types == ["NORMAL"]


def test_broker_service_uses_live_specific_allowed_order_types() -> None:
    settings = Settings(_env_file=None)
    db_system = SimpleNamespace(
        trading_mode="live",
        security_firm="",
        market="",
        currency="",
        allowed_order_types="NORMAL,MARKET",
    )

    service = _make_broker(settings, sdk=DummySdk, db_system=db_system)  # type: ignore[arg-type]
    assert service.profile.allowed_order_types == ["NORMAL", "MARKET"]


def test_broker_service_normalizes_real_env_to_live() -> None:
    settings = Settings(_env_file=None)
    db_system = SimpleNamespace(
        trading_mode="real",
        security_firm="",
        market="",
        currency="",
        allowed_order_types="",
    )

    service = _make_broker(settings, sdk=DummySdk, db_system=db_system)  # type: ignore[arg-type]
    assert service.profile.trading_mode == "live"


def test_broker_service_defaults_unknown_env_to_paper() -> None:
    settings = Settings(_env_file=None)
    db_system = SimpleNamespace(
        trading_mode="unknown",
        security_firm="",
        market="",
        currency="",
        allowed_order_types="",
    )

    service = _make_broker(settings, sdk=DummySdk, db_system=db_system)  # type: ignore[arg-type]
    assert service.profile.trading_mode == "paper"


# ------------------------------------------------------------------
# place_order session / trading_mode 伝播テスト
# ------------------------------------------------------------------


class PlaceOrderCaptureTradeContext(DummyTradeContext):
    """place_order の呼出引数をキャプチャする TradeContext。"""

    captured_calls: list[dict] = []

    def __init__(self, filter_trdmarket: str, host: str, port: int, security_firm: str) -> None:
        super().__init__(filter_trdmarket, host, port, security_firm)
        PlaceOrderCaptureTradeContext.captured_calls = []

    def place_order(
        self, code, price, qty, trd_side, order_type, trd_env,
        adjust_limit=0, acc_id=0, acc_index=0, remark=None,
        time_in_force="DAY", fill_outside_rth=False, aux_price=None,
        trail_type=None, trail_value=None, trail_spread=None,
        session="N/A", jp_acc_type="JP_GENERAL", position_id=None,
    ) -> tuple[int, list[dict[str, object]]]:
        PlaceOrderCaptureTradeContext.captured_calls.append({
            "code": code, "price": price, "qty": qty,
            "trd_side": trd_side, "order_type": order_type,
            "trd_env": trd_env, "session": session,
        })
        return 0, [{"order_id": "test-order-001"}]


class PlaceOrderCaptureSdk(DummySdk):
    OpenSecTradeContext = PlaceOrderCaptureTradeContext


class TestPlaceOrderSession:
    """place_order の session パラメータと trading_mode 伝播のテスト。"""

    def test_place_order_passes_session_all_for_live(self) -> None:
        """live モードでは place_order に session=Session.ALL が渡される。"""
        settings = Settings(
            _env_file=None,
            MOOMOO_OPEND_HOST="127.0.0.1",
            MOOMOO_OPEND_PORT=11111,
        )
        sdk = PlaceOrderCaptureSdk
        svc = _make_broker(settings, sdk=sdk, trading_mode="live")  # type: ignore[arg-type]
        result = svc.place_order("US.AAPL", "BUY", "MARKET", 10)

        assert result["status"] == "ok"
        assert result["broker_order_id"] == "test-order-001"
        calls = PlaceOrderCaptureTradeContext.captured_calls
        assert len(calls) == 1
        assert calls[0]["session"] == sdk.Session.ALL

    def test_place_order_no_session_for_paper(self) -> None:
        """paper モードでは place_order に session が渡されない（paperはALL非対応のため）。"""
        settings = Settings(
            _env_file=None,
            MOOMOO_OPEND_HOST="127.0.0.1",
            MOOMOO_OPEND_PORT=11111,
        )
        sdk = PlaceOrderCaptureSdk
        svc = _make_broker(settings, sdk=sdk, trading_mode="paper")  # type: ignore[arg-type]
        result = svc.place_order("US.AAPL", "BUY", "MARKET", 10)

        assert result["status"] == "ok"
        calls = PlaceOrderCaptureTradeContext.captured_calls
        assert len(calls) == 1
        assert calls[0].get("session") == "N/A" or "session" not in calls[0]

    def test_place_order_passes_eth_session_when_requested(self) -> None:
        """paper モードでも session=ETH 指定時は ETH が渡される。"""
        settings = Settings(
            _env_file=None,
            MOOMOO_OPEND_HOST="127.0.0.1",
            MOOMOO_OPEND_PORT=11111,
        )
        sdk = PlaceOrderCaptureSdk
        svc = _make_broker(settings, sdk=sdk, trading_mode="paper")  # type: ignore[arg-type]
        result = svc.place_order("US.AAPL", "BUY", "NORMAL", 10, price=200.0, session="ETH")

        assert result["status"] == "ok"
        calls = PlaceOrderCaptureTradeContext.captured_calls
        assert len(calls) == 1
        assert calls[0]["session"] == sdk.Session.ETH

    def test_place_order_paper_mode_uses_simulate(self) -> None:
        """trading_mode=paper では TrdEnv.SIMULATE が使われる。"""
        settings = Settings(
            _env_file=None,
            MOOMOO_OPEND_HOST="127.0.0.1",
            MOOMOO_OPEND_PORT=11111,
        )
        sdk = PlaceOrderCaptureSdk
        svc = _make_broker(settings, sdk=sdk)  # type: ignore[arg-type]
        svc.place_order("US.AAPL", "SELL", "MARKET", 5)
        calls = PlaceOrderCaptureTradeContext.captured_calls
        assert calls[0]["trd_env"] == sdk.TrdEnv.SIMULATE

    def test_place_order_live_mode_uses_real(self) -> None:
        """trading_mode=live では TrdEnv.REAL が使われる。"""
        settings = Settings(
            _env_file=None,
            MOOMOO_OPEND_HOST="127.0.0.1",
            MOOMOO_OPEND_PORT=11111,
        )
        sdk = PlaceOrderCaptureSdk
        svc = _make_broker(settings, sdk=sdk, trading_mode="live")  # type: ignore[arg-type]
        svc.place_order("US.AAPL", "BUY", "MARKET", 10)
        calls = PlaceOrderCaptureTradeContext.captured_calls
        assert calls[0]["trd_env"] == sdk.TrdEnv.REAL

    def test_trading_mode_from_db_system(self) -> None:
        """trading_mode は DB(system_settings) から解決される。"""
        settings = Settings(
            _env_file=None,
            MOOMOO_OPEND_HOST="127.0.0.1",
            MOOMOO_OPEND_PORT=11111,
        )
        sdk = PlaceOrderCaptureSdk
        svc = _make_broker(settings, sdk=sdk, trading_mode="live")  # type: ignore[arg-type]
        # trading_mode が "live" を返すことを確認
        assert svc.profile.trading_mode == "live"


# ------------------------------------------------------------------
# security_firm 環境別切り替えテスト
# ------------------------------------------------------------------


def test_broker_service_uses_paper_specific_security_firm() -> None:
    """paper モードで DB の security_firm が使用される。"""
    settings = Settings(_env_file=None)
    db_system = SimpleNamespace(
        trading_mode="paper",
        security_firm="FUTUJP",
        market="",
        currency="",
        allowed_order_types="",
    )

    service = _make_broker(settings, sdk=DummySdk, db_system=db_system)  # type: ignore[arg-type]
    assert service.profile.security_firm == DummySdk.SecurityFirm.FUTUJP


def test_broker_service_uses_live_specific_security_firm() -> None:
    """live モードで DB の security_firm が使用される。"""
    settings = Settings(_env_file=None)
    db_system = SimpleNamespace(
        trading_mode="live",
        security_firm="FUTUJP",
        market="",
        currency="",
        allowed_order_types="",
    )

    service = _make_broker(settings, sdk=DummySdk, db_system=db_system)  # type: ignore[arg-type]
    assert service.profile.security_firm == DummySdk.SecurityFirm.FUTUJP


def test_broker_service_falls_back_to_default_security_firm() -> None:
    """DB 未設定時はモード別デフォルト security_firm が使われる。"""
    settings = Settings(_env_file=None)

    live_service = _make_broker(settings, sdk=DummySdk, trading_mode="live")  # type: ignore[arg-type]
    assert live_service.profile.security_firm == DummySdk.SecurityFirm.FUTUJP

    paper_service = _make_broker(settings, sdk=DummySdk, trading_mode="paper")  # type: ignore[arg-type]
    assert paper_service.profile.security_firm == DummySdk.SecurityFirm.FUTUINC


# ------------------------------------------------------------------
# _get_currency テスト
# ------------------------------------------------------------------


def test_broker_service_currency_auto_detects_jpy_for_futujp() -> None:
    """FUTUJP の場合は currency が JPY になる。"""
    settings = Settings(_env_file=None)
    db_system = SimpleNamespace(
        trading_mode="live",
        security_firm="FUTUJP",
        market="",
        currency="",
        allowed_order_types="",
    )

    service = _make_broker(settings, sdk=DummySdk, db_system=db_system)  # type: ignore[arg-type]
    assert service.profile.currency == DummySdk.Currency.JPY


def test_broker_service_currency_auto_detects_usd_for_futuinc() -> None:
    """FUTUINC の場合は currency が USD になる。"""
    settings = Settings(_env_file=None)
    db_system = SimpleNamespace(
        trading_mode="paper",
        security_firm="FUTUINC",
        market="",
        currency="",
        allowed_order_types="",
    )

    service = _make_broker(settings, sdk=DummySdk, db_system=db_system)  # type: ignore[arg-type]
    assert service.profile.currency == DummySdk.Currency.USD


def test_broker_service_currency_db_override_takes_priority() -> None:
    """DB の currency 明示指定が自動判定より優先される。"""
    settings = Settings(_env_file=None)
    db_system = SimpleNamespace(
        trading_mode="live",
        security_firm="FUTUJP",
        market="",
        currency="HKD",
        allowed_order_types="",
    )

    service = _make_broker(settings, sdk=DummySdk, db_system=db_system)  # type: ignore[arg-type]
    assert service.profile.currency == "HKD"


def test_broker_service_currency_paper_db_override() -> None:
    """paper モードでも DB の currency が使われる。"""
    settings = Settings(_env_file=None)
    db_system = SimpleNamespace(
        trading_mode="paper",
        security_firm="FUTUINC",
        market="",
        currency="JPY",
        allowed_order_types="",
    )

    service = _make_broker(settings, sdk=DummySdk, db_system=db_system)  # type: ignore[arg-type]
    assert service.profile.currency == DummySdk.Currency.JPY


# ------------------------------------------------------------------
# _sort_accounts_by_priority テスト
# ------------------------------------------------------------------


def test_sort_accounts_prioritizes_market_matching_margin() -> None:
    """市場権限ありの CASH が最優先になる（CASH > MARGIN の順）。"""
    settings = Settings(_env_file=None)
    db_system = SimpleNamespace(trading_mode="paper", security_firm="", market="US", currency="", allowed_order_types="")
    service = _make_broker(settings, sdk=DummySdk, db_system=db_system)  # type: ignore[arg-type]

    accounts = [
        {"acc_id": 1, "trd_env": "REAL", "acc_type": "CASH", "trdmarket_auth": ["US"]},
        {"acc_id": 2, "trd_env": "REAL", "acc_type": "MARGIN", "trdmarket_auth": ["US"]},
        {"acc_id": 3, "trd_env": "REAL", "acc_type": "CASH", "trdmarket_auth": ["JP"]},
    ]
    sorted_accs = service._sort_accounts_by_priority(accounts, "US")
    # CASH + US market が先頭（CASH 優先）
    assert sorted_accs[0]["acc_id"] == 1
    # MARGIN + US market が2番目
    assert sorted_accs[1]["acc_id"] == 2
    # 市場不一致が最後
    assert sorted_accs[2]["acc_id"] == 3


def test_sort_accounts_prioritizes_market_match_over_type() -> None:
    """市場権限ありの CASH が、市場権限なしの MARGIN より優先される。"""
    settings = Settings(_env_file=None)
    db_system = SimpleNamespace(trading_mode="paper", security_firm="", market="US", currency="", allowed_order_types="")
    service = _make_broker(settings, sdk=DummySdk, db_system=db_system)  # type: ignore[arg-type]

    accounts = [
        {"acc_id": 1, "trd_env": "REAL", "acc_type": "MARGIN", "trdmarket_auth": ["JP"]},
        {"acc_id": 2, "trd_env": "REAL", "acc_type": "CASH", "trdmarket_auth": ["US"]},
    ]
    sorted_accs = service._sort_accounts_by_priority(accounts, "US")
    # CASH + US market が MARGIN + JP market より先
    assert sorted_accs[0]["acc_id"] == 2
    assert sorted_accs[1]["acc_id"] == 1


# ------------------------------------------------------------------
# get_account_information 複数口座テスト
# ------------------------------------------------------------------


class MultiAccountTradeContext(DummyTradeContext):
    """複数口座（MARGIN 空 + CASH 資金あり）を返す TradeContext。"""

    get_acc_list_calls: list = []
    accinfo_calls: list[dict] = []

    def __init__(self, filter_trdmarket, host, port, security_firm):
        super().__init__(filter_trdmarket, host, port, security_firm)
        MultiAccountTradeContext.get_acc_list_calls = []
        MultiAccountTradeContext.accinfo_calls = []

    def get_acc_list(self):
        MultiAccountTradeContext.get_acc_list_calls.append(True)
        return 0, [
            {"acc_id": 100, "trd_env": "REAL", "acc_type": "MARGIN", "trdmarket_auth": ["US"]},
            {"acc_id": 200, "trd_env": "REAL", "acc_type": "CASH", "trdmarket_auth": ["US"]},
        ]

    def accinfo_query(self, trd_env, refresh_cache=False, acc_id=0, acc_index=0, currency=None):
        call_info = {"trd_env": trd_env, "acc_id": acc_id, "currency": currency}
        MultiAccountTradeContext.accinfo_calls.append(call_info)
        if acc_id == 200:
            return 0, [{"total_assets": 54720.0, "cash": 54720.0, "currency": "JPY", "power": 54720.0}]
        return 0, [{"total_assets": 0.0, "cash": 0.0, "currency": "JPY", "power": 0.0}]


class MultiAccountSdk(DummySdk):
    OpenSecTradeContext = MultiAccountTradeContext


def test_get_account_information_prefers_funded_account() -> None:
    """資金のある口座（CASH, 54720 JPY）が優先される。"""
    settings = Settings(
        _env_file=None,
        MOOMOO_OPEND_HOST="127.0.0.1",
        MOOMOO_OPEND_PORT=11111,
    )
    service = _make_broker(settings, sdk=MultiAccountSdk, trading_mode="live")  # type: ignore[arg-type]
    result = service.get_account_information()

    assert result.status == "ok"
    assert len(result.funds) == 1
    assert result.funds[0]["total_assets"] == 54720.0
    assert result.funds[0]["cash"] == 54720.0


def test_get_account_information_stops_at_first_funded_account() -> None:
    """資金のある口座が見つかったら、それ以降の口座は照会しない。"""
    settings = Settings(
        _env_file=None,
        MOOMOO_OPEND_HOST="127.0.0.1",
        MOOMOO_OPEND_PORT=11111,
    )
    service = _make_broker(settings, sdk=MultiAccountSdk, trading_mode="live")  # type: ignore[arg-type]
    service.get_account_information()

    # CASH(200) が優先され、資金発見 → 停止（MARGIN(100) は照会されない）
    acc_ids = [c["acc_id"] for c in MultiAccountTradeContext.accinfo_calls]
    assert acc_ids == [200]
    assert len(MultiAccountTradeContext.accinfo_calls) == 1
