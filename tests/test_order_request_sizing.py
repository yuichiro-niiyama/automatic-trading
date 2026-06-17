import pytest
from pydantic import ValidationError

from app.schemas.order import OrderRequest
from app.services.trading.order_sizing import parameters_from_order_request, resolve_order_qty_with_meta


def test_order_request_requires_qty_or_notional() -> None:
    with pytest.raises(ValidationError):
        OrderRequest(symbol="US.AAPL", side="BUY")


def test_order_request_qty_only() -> None:
    req = OrderRequest(symbol="US.AAPL", side="BUY", qty=5)
    assert req.qty == 5


def test_order_request_notional_usd() -> None:
    req = OrderRequest(symbol="US.AAPL", side="BUY", order_notional_usd=100)
    params = parameters_from_order_request(
        qty=req.qty,
        order_notional_usd=req.order_notional_usd,
        use_symbol_budget=req.use_symbol_budget,
    )
    qty, src, notional_usd = resolve_order_qty_with_meta(params, price_usd=466.0)
    assert src == "notional_usd"
    assert notional_usd == 100.0
    assert qty == 0.214


def test_notional_takes_priority_over_qty() -> None:
    params = parameters_from_order_request(qty=10, order_notional_usd=100)
    qty, src, _ = resolve_order_qty_with_meta(params, price_usd=200.0)
    assert src == "notional_usd"
    assert qty == 0.5
