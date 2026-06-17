"""エントリー紐付け・損切後クールダウンのテスト。"""

from datetime import datetime, timedelta, timezone

from sqlalchemy import JSON, create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.models.trade_analytics_event import TradeAnalyticsEvent
from app.services.trading import entry_attribution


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


def test_stop_loss_cooldown_restored_from_db() -> None:
    """再起動相当（メモリクリア）後も DB の損切からクールダウンを復元する。"""
    engine = create_engine(
        "sqlite+pysqlite:///:memory:",
        future=True,
        poolclass=StaticPool,
        connect_args={"check_same_thread": False},
    )
    TradeAnalyticsEvent.__table__.c.details.type = JSON()
    TradeAnalyticsEvent.__table__.create(bind=engine, checkfirst=True)
    db: Session = sessionmaker(bind=engine, autocommit=False, autoflush=False)()
    try:
        entry_attribution._stop_loss_cooldown_until.clear()
        sl_at = datetime.now(timezone.utc) - timedelta(minutes=10)
        db.add(
            TradeAnalyticsEvent(
                event_type="STOP_LOSS_TRIGGERED",
                symbol="US.RESTORE",
                created_at=sl_at,
            )
        )
        db.commit()

        blocked, reason = entry_attribution.is_entry_blocked(
            "US.RESTORE",
            db=db,
            cooldown_minutes=45,
        )
        assert blocked is True
        assert "クールダウン" in reason
    finally:
        db.close()
