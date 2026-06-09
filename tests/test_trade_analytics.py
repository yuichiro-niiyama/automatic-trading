"""取引分析イベントの記録・集計テスト。"""

from datetime import datetime, timezone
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


def test_recommendation_helpers() -> None:
    """簡易提案ロジックが期待どおりであること。"""
    assert _symbol_recommendation(5, 1, 16.7) == "consider_remove"
    assert _symbol_recommendation(2, 4, 66.7) == "keep_priority"
    assert _symbol_recommendation(0, 0, None) == "keep_watch"
    assert _strategy_recommendation(4, 1, 20.0) == "tighten_filters"
