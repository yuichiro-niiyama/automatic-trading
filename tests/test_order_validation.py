from app.services.order_validation_service import OrderValidationService


def test_validation_pass_buy() -> None:
    """買い注文が資金・ポジション上限・重複・保有の全チェックを通過する。"""
    svc = OrderValidationService()
    result = svc.validate(
        symbol="US.AAPL", side="BUY", qty=10, price=150.0,
        available_cash=10000.0, current_position_qty=0, existing_pending_qty=0,
        max_capital_per_symbol_pct=30.0,
    )
    assert result.valid is True
    assert result.message == "ok"
    assert len(result.checks) == 4


def test_validation_fail_insufficient_cash() -> None:
    """買い注文で資金不足の場合はリジェクト。"""
    svc = OrderValidationService()
    result = svc.validate(
        symbol="US.AAPL", side="BUY", qty=100, price=150.0,
        available_cash=1000.0, current_position_qty=0, existing_pending_qty=0,
    )
    assert result.valid is False
    assert "資金不足" in result.message


def test_validation_fail_position_limit() -> None:
    """買い注文でポジション上限を超える場合はリジェクト。"""
    svc = OrderValidationService()
    result = svc.validate(
        symbol="US.AAPL", side="BUY", qty=50, price=150.0,
        available_cash=10000.0, current_position_qty=0, existing_pending_qty=0,
        max_capital_per_symbol_pct=30.0,
    )
    # max_qty = 10000 * 0.3 / 150 = 20, 50 > 20
    assert result.valid is False
    assert "上限超過" in result.message


def test_validation_fail_duplicate_order() -> None:
    """同一銘柄・方向の未決済注文がある場合はリジェクト。"""
    svc = OrderValidationService()
    result = svc.validate(
        symbol="US.AAPL", side="BUY", qty=10, price=150.0,
        available_cash=10000.0, current_position_qty=0, existing_pending_qty=5,
    )
    assert result.valid is False
    assert "未決済注文あり" in result.message


def test_validation_short_sell_allowed() -> None:
    """保有数量を超える売りは空売りとして許可される。"""
    svc = OrderValidationService()
    result = svc.validate(
        symbol="US.AAPL", side="SELL", qty=20, price=150.0,
        available_cash=10000.0, current_position_qty=10, existing_pending_qty=0,
    )
    assert result.valid is True
    assert any(c.get("result") == "short_entry" for c in result.checks)

def test_validation_fractional_qty_pass() -> None:
    """小数数量の買い注文が通過する。"""
    svc = OrderValidationService()
    result = svc.validate(
        symbol="US.AAPL", side="BUY", qty=0.5, price=150.0,
        available_cash=10000.0, current_position_qty=0, existing_pending_qty=0,
    )
    assert result.valid is True


def test_validation_uses_budget_capital_not_full_account() -> None:
    """基準元本が口座余力より小さい場合、ポジション上限は元本基準になる。"""
    svc = OrderValidationService()
    result = svc.validate(
        symbol="US.SOFI", side="BUY", qty=2000, price=10.0,
        available_cash=500000.0, current_position_qty=0, existing_pending_qty=0,
        budget_capital=50000.0,
        max_capital_per_symbol_pct=30.0,
    )
    assert result.valid is False
    assert "上限超過" in result.message
    limit_check = next(c for c in result.checks if c.get("check") == "position_limit")
    assert limit_check.get("max") == 1500.0


def test_validation_short_sell_no_position() -> None:
    """ポジションなしの売り注文（空売りエントリー）は許可される。"""
    svc = OrderValidationService()
    result = svc.validate(
        symbol="US.AAPL", side="SELL", qty=10, price=150.0,
        available_cash=10000.0, current_position_qty=0, existing_pending_qty=0,
    )
    assert result.valid is True
