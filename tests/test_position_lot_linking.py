"""建玉ロットIDによる明示的紐付けテスト。"""

from datetime import datetime, timedelta, timezone
from decimal import Decimal

from app.models.trade_analytics_event import TradeAnalyticsEvent
from app.services.analytics.position_lot_linking import (
    match_round_trips_by_lots,
    plan_closed_lots,
)


def _entry(broker_order_id: str, side: str, qty: float, at: datetime) -> TradeAnalyticsEvent:
    return TradeAnalyticsEvent(
        event_type="ORDER_FILLED",
        symbol="US.RIOT",
        side=side,
        qty=Decimal(str(qty)),
        broker_order_id=broker_order_id,
        created_at=at,
    )


def _sl(side: str, qty: float, at: datetime, *, closed_lots: list[dict]) -> TradeAnalyticsEvent:
    return TradeAnalyticsEvent(
        event_type="STOP_LOSS_TRIGGERED",
        symbol="US.RIOT",
        side=side,
        qty=Decimal(str(qty)),
        created_at=at,
        details={"closed_lots": closed_lots},
    )


class TestExplicitLotLinking:
    """broker_order_id ベースの突合。"""

    def test_closed_lots_links_exact_entry_not_fifo_neighbor(self) -> None:
        """明示 closed_lots は隣接順序に依存せず指定ロットに紐付く。"""
        t0 = datetime(2026, 6, 12, 14, 0, tzinfo=timezone.utc)
        entries = [
            _entry("402046", "SELL", 1, t0),
            _entry("402068", "SELL", 1, t0 + timedelta(seconds=2)),
        ]
        exits = [
            _sl("BUY", 1, t0 + timedelta(minutes=10), closed_lots=[
                {"entry_broker_order_id": "402046", "qty": 1},
            ]),
        ]
        matched, unmatched = match_round_trips_by_lots(entries, exits, direction="short")
        assert len(unmatched) == 1
        assert unmatched[0]["entry_broker_order_id"] == "402068"
        assert len(matched) == 1
        assert matched[0]["entry_broker_order_id"] == "402046"

    def test_plan_closed_lots_fifo_for_new_exit(self) -> None:
        """新規決済は未決済ロットへ FIFO で計画できる。"""
        t0 = datetime(2026, 6, 12, 14, 53, tzinfo=timezone.utc)
        entries = [
            _entry("402150", "BUY", 1, t0),
            _entry("402154", "BUY", 1, t0 + timedelta(seconds=20)),
        ]
        planned = plan_closed_lots(entries, [], close_qty=1)
        assert len(planned) == 1
        assert planned[0]["entry_broker_order_id"] == "402150"
        assert planned[0]["qty"] == 1

    def test_legacy_fifo_backfill_matches_without_closed_lots(self) -> None:
        """closed_lots 未設定でもレガシー FIFO で突合できる（後方互換）。"""
        t0 = datetime(2026, 6, 12, 14, 0, tzinfo=timezone.utc)
        entries = [_entry("E1", "BUY", 1, t0)]
        exits = [
            TradeAnalyticsEvent(
                event_type="STOP_LOSS_TRIGGERED",
                symbol="US.TEST",
                side="SELL",
                qty=Decimal("1"),
                created_at=t0 + timedelta(minutes=5),
            ),
        ]
        matched, unmatched = match_round_trips_by_lots(entries, exits, direction="long")
        assert len(matched) == 1
        assert len(unmatched) == 0
        assert matched[0]["entry_broker_order_id"] == "E1"

    def test_riot_scenario_two_longs_one_sl_one_unmatched(self) -> None:
        """二重ロング建玉+損切1回 → 片方のみ未紐付け（再現）。"""
        t0 = datetime(2026, 6, 12, 14, 53, tzinfo=timezone.utc)
        entries = [
            _entry("402150", "BUY", 1, t0),
            _entry("402154", "BUY", 1, t0 + timedelta(seconds=20)),
        ]
        exits = [
            _sl("SELL", 1, t0 + timedelta(minutes=49), closed_lots=[
                {"entry_broker_order_id": "402150", "qty": 1},
            ]),
        ]
        matched, unmatched = match_round_trips_by_lots(entries, exits, direction="long")
        assert len(matched) == 1
        assert len(unmatched) == 1
        assert unmatched[0]["entry_broker_order_id"] == "402154"
