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
