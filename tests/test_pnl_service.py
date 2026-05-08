"""PnlService のユニットテスト。"""

from datetime import date, datetime, timezone
from decimal import Decimal

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.config import Settings
from app.models.bot_setting import BotSetting
from app.models.daily_pnl import DailyPnl
from app.models.order import Order
from app.services.pnl_service import PnlService


@pytest.fixture
def db_session() -> Session:
    """SQLite インメモリ DB のセッションを生成する。"""
    engine = create_engine(
        "sqlite+pysqlite:///:memory:",
        future=True,
        poolclass=StaticPool,
        connect_args={"check_same_thread": False},
    )
    BotSetting.__table__.create(bind=engine, checkfirst=True)
    DailyPnl.__table__.create(bind=engine, checkfirst=True)
    Order.__table__.create(bind=engine, checkfirst=True)

    session = sessionmaker(bind=engine, autocommit=False, autoflush=False)()
    yield session
    session.close()


@pytest.fixture
def settings() -> Settings:
    """Settings を返す。"""
    return Settings()


def _seed_bot_setting(db: Session) -> None:
    """PnlService 初期化に必要な BotSetting を作成する。"""
    db.add(BotSetting(trading_mode="paper", enabled=False))
    db.commit()


class TestPnlService:
    """PnlService のテスト。"""

    def test_market_day_bounds_uses_et_4am_boundary(self, db_session: Session, settings: Settings) -> None:
        """取引日境界が ET 4:00 で計算される。"""
        _seed_bot_setting(db_session)
        svc = PnlService(db_session, settings)

        start, end = svc._market_day_bounds(date(2026, 5, 8))
        assert start == datetime(2026, 5, 8, 8, 0, 0, tzinfo=timezone.utc)
        assert end == datetime(2026, 5, 9, 8, 0, 0, tzinfo=timezone.utc)

    def test_rebuild_history_updates_trades_and_realized(self, db_session: Session, settings: Settings) -> None:
        """再集計で実現損益と勝敗件数が更新される。"""
        _seed_bot_setting(db_session)
        db_session.add(DailyPnl(
            date=date(2026, 5, 8),
            trading_mode="paper",
            realized_pl=Decimal("0"),
            unrealized_pl=Decimal("3"),
            total_pl=Decimal("3"),
            total_trades=0,
            winning_trades=0,
        ))
        db_session.add(Order(
            symbol="US.AAPL",
            side="SELL",
            order_type="MARKET",
            qty=2,
            price=Decimal("100"),
            filled_qty=2,
            filled_price=Decimal("110"),
            status="FILLED",
            trading_mode="paper",
            updated_at=datetime(2026, 5, 8, 12, 0, 0, tzinfo=timezone.utc),
        ))
        db_session.commit()

        svc = PnlService(db_session, settings)
        result = svc.rebuild_history(days=30)
        updated = db_session.query(DailyPnl).filter(DailyPnl.date == date(2026, 5, 8)).first()

        assert result.updated_days == 1
        assert updated is not None
        assert updated.realized_pl == Decimal("20")
        assert updated.total_trades == 1
        assert updated.winning_trades == 1
        assert updated.total_pl == Decimal("23")
