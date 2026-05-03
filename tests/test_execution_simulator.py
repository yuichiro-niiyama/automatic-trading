from decimal import Decimal

from app.models.order import Order
from app.services.execution_simulator import ExecutionSimulator, FillDecision


def make_order(**overrides: object) -> Order:
    defaults = {
        "id": None, "broker_order_id": None,
        "symbol": "US.AAPL", "side": "BUY", "order_type": "MARKET",
        "qty": 10, "price": None, "limit_price": None,
        "filled_qty": 0, "filled_price": None,
        "status": "PENDING", "message": None,
        "created_at": None, "updated_at": None,
    }
    defaults.update(overrides)
    return Order(**{k: v for k, v in defaults.items() if k in Order.__table__.columns})  # type: ignore[arg-type]


def test_market_order_fills_immediately() -> None:
    """MARKET 注文は即時約定。"""
    sim = ExecutionSimulator()
    order = make_order(order_type="MARKET", side="BUY")
    result = sim.evaluate(order, current_price=150.0)
    assert result.decision == FillDecision.FILL
    assert result.fill_price == 150.0


def test_market_buy_uses_ask_price() -> None:
    """買い MARKET 注文は ask 価格を優先。"""
    sim = ExecutionSimulator()
    order = make_order(order_type="MARKET", side="BUY")
    result = sim.evaluate(order, current_price=150.0, ask_price=150.5)
    assert result.decision == FillDecision.FILL
    assert result.fill_price == 150.5


def test_market_sell_uses_bid_price() -> None:
    """売り MARKET 注文は bid 価格を優先。"""
    sim = ExecutionSimulator()
    order = make_order(order_type="MARKET", side="SELL")
    result = sim.evaluate(order, current_price=150.0, bid_price=149.5)
    assert result.decision == FillDecision.FILL
    assert result.fill_price == 149.5


def test_limit_buy_fills_below_limit() -> None:
    """指値買い: 現在価格が指値以下で約定。"""
    sim = ExecutionSimulator()
    order = make_order(order_type="LIMIT", side="BUY", limit_price=Decimal("150.0"))
    result = sim.evaluate(order, current_price=148.0)
    assert result.decision == FillDecision.FILL
    assert result.fill_price == 148.0


def test_limit_buy_pending_above_limit() -> None:
    """指値買い: 現在価格が指値を上回る場合は PENDING。"""
    sim = ExecutionSimulator()
    order = make_order(order_type="LIMIT", side="BUY", limit_price=Decimal("150.0"))
    result = sim.evaluate(order, current_price=152.0)
    assert result.decision == FillDecision.PENDING


def test_limit_sell_fills_above_limit() -> None:
    """指値売り: 現在価格が指値以上で約定。"""
    sim = ExecutionSimulator()
    order = make_order(order_type="LIMIT", side="SELL", limit_price=Decimal("150.0"))
    result = sim.evaluate(order, current_price=152.0)
    assert result.decision == FillDecision.FILL


def test_limit_sell_pending_below_limit() -> None:
    """指値売り: 現在価格が指値を下回る場合は PENDING。"""
    sim = ExecutionSimulator()
    order = make_order(order_type="LIMIT", side="SELL", limit_price=Decimal("150.0"))
    result = sim.evaluate(order, current_price=148.0)
    assert result.decision == FillDecision.PENDING
