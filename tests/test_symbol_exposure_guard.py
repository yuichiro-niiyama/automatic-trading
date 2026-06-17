"""SymbolExposureGuard のユニットテスト。"""

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from app.services.trading.symbol_exposure_guard import EntryIntent, SymbolExposureGuard


class _BrokerStub:
    def __init__(self, qty: float = 0.0) -> None:
        self._qty = qty

    def get_positions(self):
        if self._qty == 0:
            return SimpleNamespace(status="ok", positions=[])
        return SimpleNamespace(
            status="ok",
            positions=[{"code": "US.SOFI", "qty": self._qty}],
        )

    def get_orders(self, history=False):
        return SimpleNamespace(status="ok", orders=[])


class _AnalyticsStub:
    def __init__(
        self,
        *,
        open_long: float = 0.0,
        open_short: float = 0.0,
        recent_fill: bool = False,
        pending_order: bool = False,
    ) -> None:
        self.repo = MagicMock()
        self.repo.has_recent_entry_fill.return_value = recent_fill
        self.repo.has_pending_entry_order.return_value = pending_order
        self._open_long = open_long
        self._open_short = open_short

    def get_open_lot_qty(self, symbol: str, direction: str) -> float:
        if direction == "long":
            return self._open_long
        return self._open_short


class TestSymbolExposureGuard:
    def test_classify_cover_short_when_db_has_short_lot(self) -> None:
        guard = SymbolExposureGuard(
            _AnalyticsStub(open_short=2.0),
            _BrokerStub(0.0),
        )
        assert guard.classify_intent("BUY", 0.0, open_short_lots=2.0) == EntryIntent.COVER_SHORT

    def test_blocks_duplicate_long_when_db_has_open_lot(self) -> None:
        guard = SymbolExposureGuard(
            _AnalyticsStub(open_long=5.0),
            _BrokerStub(0.0),
        )
        reason = guard.block_reason_for_new_entry("US.SOFI", "BUY")
        assert reason is not None
        assert "ロング" in reason

    def test_blocks_open_long_when_short_lot_in_db(self) -> None:
        guard = SymbolExposureGuard(
            _AnalyticsStub(open_short=3.0),
            _BrokerStub(0.0),
        )
        reason = guard.block_reason_for_new_entry("US.SOFI", "BUY")
        assert reason is not None
        assert "買戻し" in reason

    def test_allows_cover_short(self) -> None:
        guard = SymbolExposureGuard(
            _AnalyticsStub(open_short=3.0),
            _BrokerStub(-3.0),
        )
        assert guard.block_reason_for_new_entry("US.SOFI", "BUY") is None

    def test_blocks_recent_entry_fill(self) -> None:
        guard = SymbolExposureGuard(
            _AnalyticsStub(recent_fill=True),
            _BrokerStub(0.0),
        )
        reason = guard.block_reason_for_new_entry("US.SOFI", "SELL")
        assert reason is not None


class TestPickOneSignalPerSymbol:
    def test_picks_highest_score_per_symbol(self) -> None:
        from app.services.trading.loop import TradingLoop

        targets = [
            {"symbol": "US.SOFI", "strategy_name": "a"},
            {"symbol": "US.SOFI", "strategy_name": "b"},
            {"symbol": "US.AAPL", "strategy_name": "c"},
        ]
        results = [
            SimpleNamespace(signal="BUY", score=0.5),
            SimpleNamespace(signal="BUY", score=0.9),
            SimpleNamespace(signal="SELL", score=0.7),
        ]
        picked = TradingLoop._pick_one_signal_per_symbol(targets, results)
        assert len(picked) == 2
        sofi = next(p for p in picked if p[0]["symbol"] == "US.SOFI")
        assert sofi[0]["strategy_name"] == "b"
        assert sofi[1].score == 0.9
