"""取引分析イベントの記録・集計テスト。"""

from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest
from sqlalchemy import JSON, create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.models.strategy_config import StrategyConfig
from app.models.strategy_set import StrategySet, StrategySetStrategy, StrategySetSymbol
from app.models.trade_analytics_event import TradeAnalyticsEvent
from app.models.watchlist_item import WatchlistItem
from app.services.trade_analytics_service import (
    TradeAnalyticsService,
    _strategy_recommendation,
    _symbol_recommendation,
)


@pytest.fixture
def db_session() -> Session:
    """SQLite 用に JSONB を JSON に差し替えてテーブルを作成する。"""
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


def test_record_signal_event(db_session: Session) -> None:
    """シグナルイベントが記録できること。"""
    svc = TradeAnalyticsService(db_session)
    idem = "SIGNAL:BUY:US.SOFI:VWAP (5万円):202601011200"
    entry = svc.record(
        "SIGNAL_BUY",
        symbol="US.SOFI",
        strategy_name="VWAP (5万円)",
        strategy_type="vwap_reversion",
        signal="BUY",
        score=0.75,
        price=12.5,
        trading_mode="paper",
        message="Below VWAP band.",
        idempotency_key=idem,
    )
    db_session.commit()
    assert entry is not None
    rows = svc.get_events(symbol="US.SOFI", days=7)
    assert len(rows) == 1
    assert rows[0].event_type == "SIGNAL_BUY"

    dup = svc.record(
        "SIGNAL_BUY",
        symbol="US.SOFI",
        strategy_name="VWAP (5万円)",
        idempotency_key=idem,
    )
    db_session.commit()
    assert dup is None
    assert len(svc.get_events(symbol="US.SOFI", days=7)) == 1


def test_build_tuning_summary(db_session: Session) -> None:
    """銘柄・戦略別サマリが集計できること。"""
    svc = TradeAnalyticsService(db_session)
    now = datetime.now(timezone.utc)
    db_session.add(
        TradeAnalyticsEvent(
            event_type="STOP_LOSS_TRIGGERED",
            symbol="US.MU",
            strategy_name=None,
            change_pct=Decimal("-1.2"),
            created_at=now,
        )
    )
    db_session.add(
        TradeAnalyticsEvent(
            event_type="TAKE_PROFIT_TRIGGERED",
            symbol="US.SOFI",
            strategy_name="VWAP (5万円)",
            strategy_type="vwap_reversion",
            change_pct=Decimal("1.8"),
            created_at=now,
        )
    )
    db_session.add(
        TradeAnalyticsEvent(
            event_type="TAKE_PROFIT_TRIGGERED",
            symbol="US.SOFI",
            strategy_name="VWAP (5万円)",
            strategy_type="vwap_reversion",
            change_pct=Decimal("2.0"),
            created_at=now,
        )
    )
    db_session.commit()

    db_session.add(
        TradeAnalyticsEvent(
            event_type="SESSION_CLOSE_TRIGGERED",
            symbol="US.SOFI",
            strategy_name="VWAP (5万円)",
            side="SELL",
            qty=Decimal("6"),
            details={"exit_channel": "session_close", "entry_strategy_name": "VWAP (5万円)"},
            created_at=now,
        )
    )
    db_session.add(
        TradeAnalyticsEvent(
            event_type="ORDER_CREATED",
            symbol="US.SOFI",
            strategy_name="VWAP (5万円)",
            side="BUY",
            qty=Decimal("3"),
            created_at=now,
        )
    )
    db_session.commit()

    summary = svc.build_tuning_summary(period="30d")
    symbols = {r["symbol"]: r for r in summary["by_symbol"]}
    assert symbols["US.SOFI"]["take_profit"] == 2
    assert symbols["US.SOFI"]["session_close"] == 1
    assert symbols["US.SOFI"]["total_exits"] == 3
    assert symbols["US.SOFI"]["recommendation"] == "keep_watch"
    assert symbols["US.MU"]["stop_loss"] == 1
    assert summary["totals"]["total_exits"] == 4

    strategies = {r["strategy_name"]: r for r in summary["by_strategy"]}
    assert strategies["VWAP (5万円)"]["take_profit"] == 2
    assert "終場前自動決済" not in strategies


def test_record_session_close(db_session: Session) -> None:
    """終場決済が注文イベントごと記録されること。"""
    svc = TradeAnalyticsService(db_session)
    svc.record_session_close(
        symbol="US.NIO",
        side="SELL",
        qty=9,
        broker_order_id="399499",
        status="FILLED",
        trading_mode="paper",
        reason="auto_session_close",
    )
    db_session.commit()
    events = svc.get_events(symbol="US.NIO", days=7)
    types = {e.event_type for e in events}
    assert "SESSION_CLOSE_TRIGGERED" in types
    assert "ORDER_CREATED" in types
    assert "ORDER_FILLED" in types


def test_short_entry_sell_does_not_close_long(db_session: Session) -> None:
    """ショート建玉の SELL 約定をロング決済と突合しないこと。"""
    now = datetime.now(timezone.utc)
    long_ent = TradeAnalyticsEvent(
        event_type="ORDER_FILLED",
        symbol="US.SOFI",
        strategy_name="VWAP",
        side="BUY",
        qty=Decimal("3"),
        created_at=now,
    )
    short_open = TradeAnalyticsEvent(
        event_type="ORDER_FILLED",
        symbol="US.SOFI",
        strategy_name="ORB",
        side="SELL",
        qty=Decimal("3"),
        created_at=now + timedelta(seconds=10),
    )
    session_close = TradeAnalyticsEvent(
        event_type="SESSION_CLOSE_TRIGGERED",
        symbol="US.SOFI",
        side="BUY",
        qty=Decimal("3"),
        created_at=now + timedelta(hours=2),
    )
    all_exits = [short_open, session_close]
    long_matched, long_unmatched = TradeAnalyticsService.match_round_trips(
        [long_ent],
        TradeAnalyticsService._filter_exits_for_direction(all_exits, "long"),
        direction="long",
    )
    assert len(long_matched) == 0
    assert len(long_unmatched) == 1

    short_matched, short_unmatched = TradeAnalyticsService.match_round_trips(
        [short_open],
        TradeAnalyticsService._filter_exits_for_direction(all_exits, "short"),
        direction="short",
    )
    assert len(short_matched) == 1
    assert short_matched[0]["exit_event_type"] == "SESSION_CLOSE_TRIGGERED"
    assert len(short_unmatched) == 0


def test_match_round_trips_pairs_fifo(db_session: Session) -> None:
    """エントリーと決済が時系列で突合されること。"""
    now = datetime.now(timezone.utc)
    ent = TradeAnalyticsEvent(
        event_type="ORDER_FILLED",
        symbol="US.NIO",
        strategy_name="ORB",
        side="BUY",
        qty=Decimal("9"),
        created_at=now,
    )
    ex_sl = TradeAnalyticsEvent(
        event_type="STOP_LOSS_TRIGGERED",
        symbol="US.NIO",
        side="SELL",
        qty=Decimal("9"),
        created_at=now + timedelta(minutes=1),
    )
    ex_close = TradeAnalyticsEvent(
        event_type="SESSION_CLOSE_TRIGGERED",
        symbol="US.NIO",
        side="SELL",
        qty=Decimal("9"),
        created_at=now + timedelta(hours=2),
    )
    matched, unmatched = TradeAnalyticsService.match_round_trips([ent], [ex_sl, ex_close])
    assert len(matched) == 1
    assert matched[0]["exit_kind"] == "損切"
    assert len(unmatched) == 0


def test_build_tuning_summary_includes_unmatched(db_session: Session) -> None:
    """決済未記録エントリーが unmatched_entries に載ること。"""
    svc = TradeAnalyticsService(db_session)
    now = datetime.now(timezone.utc)
    db_session.add(
        TradeAnalyticsEvent(
            event_type="ORDER_FILLED",
            symbol="US.ORPHAN",
            strategy_name="VWAP",
            side="BUY",
            qty=Decimal("1"),
            created_at=now,
        )
    )
    db_session.commit()
    summary = svc.build_tuning_summary(period="30d")
    assert summary["totals"]["open_round_trips"] >= 1
    assert any(r["symbol"] == "US.ORPHAN" for r in summary["unmatched_entries"])


def test_repair_pending_close_fills(db_session: Session, monkeypatch) -> None:
    """PENDING の決済注文が後から FILLED になれば約定を補完できること。"""
    from decimal import Decimal
    from unittest.mock import MagicMock

    from app.schemas.order import OrderResponse
    from app.services.trading_service import TradingService

    analytics = TradeAnalyticsService(db_session)
    analytics.record_broker_order(
        symbol="US.RIOT",
        side="BUY",
        qty=1,
        broker_order_id="400258",
        status="PENDING",
        trading_mode="paper",
        close_reason="auto_session_close",
    )
    db_session.commit()

    trading = TradingService.__new__(TradingService)
    trading.db = db_session
    trading.analytics = analytics
    filled = OrderResponse(
        broker_order_id="400258",
        symbol="US.RIOT",
        side="BUY",
        order_type="MARKET",
        qty=Decimal("1"),
        limit_price=None,
        status="FILLED",
        sizing_method=None,
        order_notional_usd=None,
        message="ok",
        created_at=datetime.now(timezone.utc),
        filled_price=Decimal("10.5"),
        filled_qty=Decimal("1"),
    )
    monkeypatch.setattr(trading, "_fetch_order_response", lambda _id: filled)
    assert trading.repair_pending_close_fills() == 1
    db_session.commit()
    types = {e.event_type for e in analytics.get_events(symbol="US.RIOT", days=7)}
    assert "ORDER_FILLED" in types


def test_session_close_order_ledger_action(db_session: Session) -> None:
    """終場決済の注文行が建/決=終場になること。"""
    from app.services.trade_analytics_service import _ledger_item

    svc = TradeAnalyticsService(db_session)
    svc.record_session_close(
        symbol="US.RIOT",
        side="BUY",
        qty=1,
        broker_order_id="400258",
        status="PENDING",
        trading_mode="paper",
        reason="取引セッション終了前の自動決済（Bot設定）",
        strategy_name="ORB",
    )
    db_session.commit()
    order_ev = next(
        e for e in svc.get_events(symbol="US.RIOT", days=7)
        if e.event_type == "ORDER_CREATED"
    )
    row = _ledger_item(order_ev)
    assert row["action"] == "終場"
    assert row["position_side"] == "ショート"


def test_recommendation_helpers() -> None:
    """簡易提案ロジックが期待どおりであること。"""
    assert _symbol_recommendation(5, 1, 16.7) == "consider_remove"
    assert _symbol_recommendation(2, 4, 66.7) == "keep_priority"
    assert _symbol_recommendation(0, 0, None) == "keep_watch"
    assert _strategy_recommendation(4, 1, 20.0) == "tighten_filters"
