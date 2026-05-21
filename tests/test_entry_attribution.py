"""エントリー紐付け・損切後クールダウンのテスト。"""

from app.services import entry_attribution


def test_stop_loss_cooldown_blocks_entry() -> None:
    """損切記録後は同一銘柄の新規エントリーがブロックされる。"""
    entry_attribution._entry_by_symbol.clear()
    entry_attribution._stop_loss_cooldown_until.clear()

    entry_attribution.record_entry("US.TEST", "VWAP", "vwap_reversion")
    entry_attribution.record_stop_loss("US.TEST", cooldown_minutes=45)

    blocked, reason = entry_attribution.is_entry_blocked("US.TEST")
    assert blocked is True
    assert "クールダウン" in reason

    entry = entry_attribution.get_entry("US.TEST")
    assert entry is None
