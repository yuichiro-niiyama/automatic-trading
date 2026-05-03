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


def test_partial_fill_with_ratio() -> None:
    """fill_ratio が 1.0 未満の場合、PARTIAL が返る。"""
    sim = ExecutionSimulator(fill_ratio=0.6)
    order = make_order(order_type="MARKET", side="BUY", qty=10)
    result = sim.evaluate(order, current_price=150.0)
    assert result.decision == FillDecision.PARTIAL
    assert result.filled_qty == 6  # 0.6 * 10 = 6


def test_partial_fill_on_already_partially_filled() -> None:
    """既に部分約定済みの注文は残数量に対して部分的に約定。"""
    sim = ExecutionSimulator(fill_ratio=0.5)
    order = make_order(order_type="MARKET", side="BUY", qty=10, filled_qty=6)
    result = sim.evaluate(order, current_price=150.0)
    # 残 4 の 50% = 2 が約定（残 4 > 2 なので PARTIAL）
    assert result.decision == FillDecision.PARTIAL
    assert result.filled_qty == 2


def test_partial_fill_rounds_up_on_small_remaining() -> None:
    """fill_ratio が小さくても最低 1 株は約定。"""
    sim = ExecutionSimulator(fill_ratio=0.01)
    order = make_order(order_type="MARKET", side="BUY", qty=5)
    result = sim.evaluate(order, current_price=150.0)
    assert result.decision == FillDecision.PARTIAL
    assert result.filled_qty == 1  # max(1, int(5*0.01)) = 1


def test_fully_filled_order_returns_fill_with_zero_qty() -> None:
    """既に全量約定済みの注文は FILL + filled_qty=0 が返る。"""
    sim = ExecutionSimulator()
    order = make_order(order_type="MARKET", side="BUY", qty=10, filled_qty=10)
    result = sim.evaluate(order, current_price=150.0)
    assert result.decision == FillDecision.FILL
    assert result.filled_qty == 0
