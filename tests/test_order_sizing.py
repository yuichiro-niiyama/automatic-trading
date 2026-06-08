from types import SimpleNamespace

from app.services.order_sizing import floor_qty, resolve_order_qty


def test_resolve_qty_from_order_notional_usd() -> None:
    """$100・AMD $466 なら約 0.214 株。"""
    qty = resolve_order_qty(
        {"order_notional_usd": 100},
        price_usd=466.0,
    )
    assert qty == 0.214


def test_resolve_qty_from_small_notional_usd() -> None:
    qty = resolve_order_qty(
        {"order_notional_usd": 10},
        price_usd=466.0,
    )
    assert qty == 0.021


def test_resolve_qty_from_use_symbol_budget() -> None:
    bot = SimpleNamespace(base_capital=1000, max_capital_per_symbol_pct=10)
    qty = resolve_order_qty(
        {"use_symbol_budget": True},
        price_usd=200.0,
        bot_setting=bot,
    )
    # 1000*10% = $100 → 0.5 shares
    assert qty == 0.5


def test_resolve_qty_fallback_to_qty_param() -> None:
    qty = resolve_order_qty({"qty": 5}, price_usd=100.0)
    assert qty == 5.0


def test_resolve_qty_zero_when_price_missing() -> None:
    assert resolve_order_qty({"order_notional_usd": 100}, price_usd=0) == 0.0


def test_floor_qty() -> None:
    assert floor_qty(0.214567) == 0.214
