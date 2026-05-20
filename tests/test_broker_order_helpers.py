from datetime import datetime
from zoneinfo import ZoneInfo

from app.services.broker_order_helpers import broker_row_to_response, parse_moomoo_time

ET = ZoneInfo("America/New_York")


def test_parse_moomoo_time_with_milliseconds() -> None:
    dt = parse_moomoo_time("2021-09-06 10:17:52.465")
    assert dt == datetime(2021, 9, 6, 10, 17, 52, 465000, tzinfo=ET)


def test_parse_moomoo_time_without_milliseconds() -> None:
    dt = parse_moomoo_time("2021-09-06 10:17:52")
    assert dt == datetime(2021, 9, 6, 10, 17, 52, tzinfo=ET)


def test_broker_row_to_response_maps_moomoo_time_fields() -> None:
    resp = broker_row_to_response({
        "order_id": "123",
        "code": "US.AAPL",
        "order_status": "FILLED_ALL",
        "trd_side": "BUY",
        "order_type": "MARKET",
        "qty": 10,
        "price": 0,
        "dealt_qty": 10,
        "dealt_avg_price": 250.5,
        "create_time": "2026-05-20 09:30:00",
        "updated_time": "2026-05-20 09:30:05.123",
        "session": "RTH",
    })
    assert resp is not None
    assert resp.created_at == datetime(2026, 5, 20, 9, 30, 0, tzinfo=ET)
    assert resp.updated_at == datetime(2026, 5, 20, 9, 30, 5, 123000, tzinfo=ET)
