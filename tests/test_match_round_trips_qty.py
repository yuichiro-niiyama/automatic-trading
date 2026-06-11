"""建玉↔決済突合の株数・方向・部分約定テスト（網羅用）。"""

from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest
from sqlalchemy import JSON, create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.models.trade_analytics_event import TradeAnalyticsEvent
from app.services.trade_analytics_service import TradeAnalyticsService


@pytest.fixture
def db_session() -> Session:
    engine = create_engine(
        "sqlite+pysqlite:///:memory:",
        future=True,
        poolclass=StaticPool,
        connect_args={"check_same_thread": False},
    )
    TradeAnalyticsEvent.__table__.c.details.type = JSON()
    TradeAnalyticsEvent.__table__.create(bind=engine, checkfirst=True)
    session = sessionmaker(bind=engine, autocommit=False, autoflush=False)()
    yield session
    session.close()


def _fill(side: str, qty: float, at: datetime, *, strategy: str = "ORB") -> TradeAnalyticsEvent:
    return TradeAnalyticsEvent(
        event_type="ORDER_FILLED",
        symbol="US.TEST",
        strategy_name=strategy,
        side=side,
        qty=Decimal(str(qty)),
        created_at=at,
    )


def _exit(etype: str, side: str, qty: float, at: datetime) -> TradeAnalyticsEvent:
    return TradeAnalyticsEvent(
        event_type=etype,
        symbol="US.TEST",
        side=side,
        qty=Decimal(str(qty)),
        created_at=at,
    )


def _filter_long(exits: list[TradeAnalyticsEvent]) -> list[TradeAnalyticsEvent]:
    return TradeAnalyticsService._filter_exits_for_direction(exits, "long")


def _filter_short(exits: list[TradeAnalyticsEvent]) -> list[TradeAnalyticsEvent]:
    return TradeAnalyticsService._filter_exits_for_direction(exits, "short")


class TestQtyAwareMatching:
    """株数単位 FIFO 突合。"""

    def test_one_entry_two_partial_exits_10_to_5_and_5(self) -> None:
        """10株建玉 → 5株+5株の決済で未紐付けゼロ。"""
        t0 = datetime(2026, 6, 10, 14, 0, tzinfo=timezone.utc)
        entries = [_fill("BUY", 10, t0)]
        exits = [
            _exit("TAKE_PROFIT_TRIGGERED", "SELL", 5, t0 + timedelta(minutes=10)),
            _exit("TAKE_PROFIT_TRIGGERED", "SELL", 5, t0 + timedelta(minutes=20)),
        ]
        matched, unmatched = TradeAnalyticsService.match_round_trips(
            entries, _filter_long(exits), direction="long",
        )
        assert len(unmatched) == 0
        assert len(matched) == 2
        assert sum(m["qty"] for m in matched) == 10

    def test_two_entries_one_full_exit_5_and_5_to_10(self) -> None:
        """5株+5株の建玉 → 10株決済で未紐付けゼロ。"""
        t0 = datetime(2026, 6, 10, 14, 0, tzinfo=timezone.utc)
        entries = [
            _fill("BUY", 5, t0),
            _fill("BUY", 5, t0 + timedelta(seconds=30)),
        ]
        exits = [_exit("SESSION_CLOSE_TRIGGERED", "SELL", 10, t0 + timedelta(hours=2))]
        matched, unmatched = TradeAnalyticsService.match_round_trips(
            entries, _filter_long(exits), direction="long",
        )
        assert len(unmatched) == 0
        assert len(matched) == 2
        assert matched[0]["qty"] == 5
        assert matched[1]["qty"] == 5

    def test_partial_close_leaves_open_qty(self) -> None:
        """10株建玉 → 5株決済のみなら未紐付け5株。"""
        t0 = datetime(2026, 6, 10, 14, 0, tzinfo=timezone.utc)
        entries = [_fill("BUY", 10, t0)]
        exits = [_exit("STOP_LOSS_TRIGGERED", "SELL", 5, t0 + timedelta(minutes=5))]
        matched, unmatched = TradeAnalyticsService.match_round_trips(
            entries, _filter_long(exits), direction="long",
        )
        assert len(matched) == 1
        assert matched[0]["qty"] == 5
        assert len(unmatched) == 1
        assert unmatched[0]["qty"] == 5

    def test_short_10_partial_buy_cover_5_and_5(self) -> None:
        """ショート10株 → 買い戻し5+5。"""
        t0 = datetime(2026, 6, 10, 14, 0, tzinfo=timezone.utc)
        entries = [_fill("SELL", 10, t0)]
        exits = [
            _exit("TAKE_PROFIT_TRIGGERED", "BUY", 5, t0 + timedelta(minutes=10)),
            _exit("TAKE_PROFIT_TRIGGERED", "BUY", 5, t0 + timedelta(minutes=20)),
        ]
        matched, unmatched = TradeAnalyticsService.match_round_trips(
            entries, _filter_short(exits), direction="short",
        )
        assert len(unmatched) == 0
        assert sum(m["qty"] for m in matched) == 10

    def test_exit_before_entry_is_ignored(self) -> None:
        """建玉より前の決済イベントは突合に使わない。"""
        t0 = datetime(2026, 6, 10, 14, 0, tzinfo=timezone.utc)
        entries = [_fill("BUY", 10, t0)]
        exits = [
            _exit("STOP_LOSS_TRIGGERED", "SELL", 10, t0 - timedelta(minutes=1)),
            _exit("TAKE_PROFIT_TRIGGERED", "SELL", 10, t0 + timedelta(minutes=1)),
        ]
        matched, unmatched = TradeAnalyticsService.match_round_trips(
            entries, _filter_long(exits), direction="long",
        )
        assert len(unmatched) == 0
        assert len(matched) == 1
        assert matched[0]["qty"] == 10

    def test_short_entry_sell_not_long_exit(self) -> None:
        """ショート建のSELLはロング決済プールに入らない。"""
        t0 = datetime(2026, 6, 10, 14, 0, tzinfo=timezone.utc)
        long_ent = _fill("BUY", 3, t0, strategy="VWAP")
        short_ent = _fill("SELL", 3, t0 + timedelta(seconds=10), strategy="ORB")
        session = _exit("SESSION_CLOSE_TRIGGERED", "BUY", 3, t0 + timedelta(hours=2))
        all_exits = [short_ent, session]

        long_m, long_u = TradeAnalyticsService.match_round_trips(
            [long_ent],
            TradeAnalyticsService._filter_exits_for_direction(all_exits, "long"),
            direction="long",
        )
        assert len(long_m) == 0
        assert len(long_u) == 1

        short_m, short_u = TradeAnalyticsService.match_round_trips(
            [short_ent],
            TradeAnalyticsService._filter_exits_for_direction(all_exits, "short"),
            direction="short",
        )
        assert len(short_u) == 0
        assert len(short_m) == 1

    def test_multiple_short_entries_partial_covers_2_2_2(self) -> None:
        """ショート3+3 → 買い戻し2+2+2で全量突合。"""
        t0 = datetime(2026, 6, 10, 14, 0, tzinfo=timezone.utc)
        entries = [
            _fill("SELL", 3, t0),
            _fill("SELL", 3, t0 + timedelta(minutes=1)),
        ]
        exits = [
            _exit("TAKE_PROFIT_TRIGGERED", "BUY", 2, t0 + timedelta(minutes=10)),
            _exit("TAKE_PROFIT_TRIGGERED", "BUY", 2, t0 + timedelta(minutes=11)),
            _exit("TAKE_PROFIT_TRIGGERED", "BUY", 2, t0 + timedelta(minutes=12)),
        ]
        matched, unmatched = TradeAnalyticsService.match_round_trips(
            entries, _filter_short(exits), direction="short",
        )
        assert len(unmatched) == 0
        assert sum(m["qty"] for m in matched) == 6

    def test_long_and_short_same_symbol_isolated(self) -> None:
        """同日同銘柄でロングとショートが混在しても互いに突合しない。"""
        t0 = datetime(2026, 6, 10, 14, 0, tzinfo=timezone.utc)
        long_ent = _fill("BUY", 10, t0, strategy="VWAP")
        short_ent = _fill("SELL", 5, t0 + timedelta(hours=1), strategy="ORB")
        long_exit = _exit("TAKE_PROFIT_TRIGGERED", "SELL", 10, t0 + timedelta(hours=2))
        short_exit = _exit("SESSION_CLOSE_TRIGGERED", "BUY", 5, t0 + timedelta(hours=3))
        all_exits = [long_exit, short_exit]

        long_m, long_u = TradeAnalyticsService.match_round_trips(
            [long_ent],
            TradeAnalyticsService._filter_exits_for_direction(all_exits, "long"),
            direction="long",
        )
        short_m, short_u = TradeAnalyticsService.match_round_trips(
            [short_ent],
            TradeAnalyticsService._filter_exits_for_direction(all_exits, "short"),
            direction="short",
        )
        assert len(long_u) == 0 and long_m[0]["qty"] == 10
        assert len(short_u) == 0 and short_m[0]["qty"] == 5

    def test_exit_split_across_two_entry_lots(self) -> None:
        """1回の決済が複数建玉にまたがって充当される。"""
        t0 = datetime(2026, 6, 10, 14, 0, tzinfo=timezone.utc)
        entries = [
            _fill("BUY", 4, t0),
            _fill("BUY", 6, t0 + timedelta(seconds=5)),
        ]
        exits = [_exit("STOP_LOSS_TRIGGERED", "SELL", 7, t0 + timedelta(minutes=5))]
        matched, unmatched = TradeAnalyticsService.match_round_trips(
            entries, _filter_long(exits), direction="long",
        )
        assert len(matched) == 2
        assert matched[0]["qty"] == 4
        assert matched[1]["qty"] == 3
        assert len(unmatched) == 1
        assert unmatched[0]["qty"] == 3

    def test_duplicate_entries_one_exit_one_unmatched(self) -> None:
        """建玉2件・決済1件（株数同じ）→ 片方未紐付け（SOFI再現）。"""
        t0 = datetime(2026, 6, 10, 17, 31, 59, tzinfo=timezone.utc)
        entries = [
            _fill("SELL", 3, t0),
            _fill("SELL", 3, t0 + timedelta(seconds=10)),
        ]
        exits = [_exit("SESSION_CLOSE_TRIGGERED", "BUY", 3, t0 + timedelta(hours=2))]
        matched, unmatched = TradeAnalyticsService.match_round_trips(
            entries, _filter_short(exits), direction="short",
        )
        assert len(matched) == 1
        assert matched[0]["qty"] == 3
        assert len(unmatched) == 1
        assert unmatched[0]["qty"] == 3


class TestCloseDirection:
    """決済方向の判定。"""

    def test_entry_sell_fill_has_no_close_direction(self) -> None:
        ev = _fill("SELL", 3, datetime.now(timezone.utc))
        assert TradeAnalyticsService.close_direction(ev) is None

    def test_close_sell_fill_with_reason_is_long_exit(self) -> None:
        ev = TradeAnalyticsEvent(
            event_type="ORDER_FILLED",
            symbol="US.TEST",
            side="SELL",
            qty=Decimal("5"),
            details={"close_reason": "take_profit"},
            created_at=datetime.now(timezone.utc),
        )
        assert TradeAnalyticsService.close_direction(ev) == "long"
