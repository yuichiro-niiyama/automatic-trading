from types import SimpleNamespace

from app.services.trading.order_sizing import floor_qty, resolve_order_qty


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


def test_whole_shares_only_from_notional() -> None:
    """$50・株価$15 → 3株（ペーパー整数株）。"""
    qty = resolve_order_qty(
        {"order_notional_usd": 50, "whole_shares_only": True},
        price_usd=15.0,
    )
    assert qty == 3.0


def test_whole_shares_only_minimum_one_share() -> None:
    """$50・株価$48 → 1株。"""
    qty = resolve_order_qty(
        {"order_notional_usd": 50, "whole_shares_only": True},
        price_usd=48.0,
    )
    assert qty == 1.0


def test_whole_shares_only_cannot_afford_one() -> None:
    """$50・株価$55 → 注文不可。"""
    qty = resolve_order_qty(
        {"order_notional_usd": 50, "whole_shares_only": True},
        price_usd=55.0,
    )
    assert qty == 0.0
