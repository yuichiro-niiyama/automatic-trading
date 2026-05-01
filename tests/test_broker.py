from app.core.config import Settings
from app.services.broker_service import BrokerService


class DummyConnection:
    def __enter__(self) -> "DummyConnection":
        return self

    def __exit__(self, *_args: object) -> None:
        return None


def test_broker_service_returns_ok_when_opend_is_reachable(monkeypatch) -> None:
    def fake_create_connection(_address: tuple[str, int], timeout: int) -> DummyConnection:
        assert timeout == 3
        return DummyConnection()

    monkeypatch.setattr("app.services.broker_service.socket.create_connection", fake_create_connection)

    settings = Settings(
        _env_file=None,
        MOOMOO_OPEND_HOST="127.0.0.1",
        MOOMOO_OPEND_PORT=11111,
        MOOMOO_TRADING_ENV="paper",
        MOOMOO_MARKET="US",
    )
    result = BrokerService(settings).check_opend_status()

    assert result.status == "ok"
    assert result.host == "127.0.0.1"
    assert result.port == 11111
    assert result.trading_env == "paper"
    assert result.market == "US"


def test_broker_service_returns_error_when_opend_is_not_reachable(monkeypatch) -> None:
    def fake_create_connection(_address: tuple[str, int], timeout: int) -> None:
        assert timeout == 3
        raise OSError("connection refused")

    monkeypatch.setattr("app.services.broker_service.socket.create_connection", fake_create_connection)

    settings = Settings(_env_file=None, MOOMOO_OPEND_HOST="127.0.0.1", MOOMOO_OPEND_PORT=11111)
    result = BrokerService(settings).check_opend_status()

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

    def close(self) -> None:
        self.closed = True


class DummySdk:
    class TrdEnv:
        REAL = "REAL"
        SIMULATE = "SIMULATE"

    class TrdMarket:
        US = "US"

    class SecurityFirm:
        FUTUINC = "FUTUINC"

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
        return 0, [{"acc_id": 1, "trd_env": "SIMULATE", "trdmarket_auth": ["US"]}]

    def accinfo_query(self, trd_env: str) -> tuple[int, list[dict[str, object]]]:
        assert trd_env == "SIMULATE"
        return 0, [{"power": 100000.0, "cash": 100000.0}]

    def position_list_query(self, position_market: str, trd_env: str) -> tuple[int, list[dict[str, object]]]:
        assert position_market == "US"
        assert trd_env == "SIMULATE"
        return 0, [{"code": "US.AAPL", "qty": 10}]

    def close(self) -> None:
        self.closed = True


DummySdk.OpenSecTradeContext = DummyTradeContext


def test_broker_service_checks_sdk_connection() -> None:
    settings = Settings(_env_file=None, MOOMOO_OPEND_HOST="127.0.0.1", MOOMOO_OPEND_PORT=11111)

    result = BrokerService(settings, sdk=DummySdk).check_sdk_connection()  # type: ignore[arg-type]

    assert result.status == "ok"
    assert result.qot_logined is True
    assert result.trd_logined is False
    assert result.server_version == "100"
    assert result.program_status == "READY"


def test_broker_service_gets_market_snapshot() -> None:
    settings = Settings(_env_file=None, MOOMOO_OPEND_HOST="127.0.0.1", MOOMOO_OPEND_PORT=11111)

    result = BrokerService(settings, sdk=DummySdk).get_market_snapshot(["US.AAPL"])  # type: ignore[arg-type]

    assert result.status == "ok"
    assert result.symbols == ["US.AAPL"]
    assert result.rows == [{"code": "US.AAPL", "last_price": 123.45}]


def test_broker_service_normalizes_nan_values() -> None:
    service = BrokerService(Settings(_env_file=None))

    result = service._normalize_payload({"value": float("nan")})

    assert result == {"value": None}


def test_broker_service_gets_account_information() -> None:
    settings = Settings(_env_file=None, MOOMOO_OPEND_HOST="127.0.0.1", MOOMOO_OPEND_PORT=11111)

    result = BrokerService(settings, sdk=DummySdk).get_account_information()  # type: ignore[arg-type]

    assert result.status == "ok"
    assert result.accounts == [{"acc_id": 1, "trd_env": "SIMULATE", "trdmarket_auth": ["US"]}]
    assert result.funds == [{"power": 100000.0, "cash": 100000.0}]


def test_broker_service_gets_positions() -> None:
    settings = Settings(_env_file=None, MOOMOO_OPEND_HOST="127.0.0.1", MOOMOO_OPEND_PORT=11111)

    result = BrokerService(settings, sdk=DummySdk).get_positions()  # type: ignore[arg-type]

    assert result.status == "ok"
    assert result.positions == [{"code": "US.AAPL", "qty": 10}]
