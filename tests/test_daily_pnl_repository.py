"""DailyPnlRepository のユニットテスト。"""

from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.models.daily_pnl import DailyPnl
from app.repositories.daily_pnl_repository import DailyPnlRepository


@pytest.fixture
def db_session() -> Session:
    """SQLite インメモリ DB のセッションを生成する。"""
    engine = create_engine(
        "sqlite+pysqlite:///:memory:",
        future=True,
        poolclass=StaticPool,
        connect_args={"check_same_thread": False},
    )
    DailyPnl.__table__.create(bind=engine, checkfirst=True)
    session = sessionmaker(bind=engine, autocommit=False, autoflush=False)()
    yield session
    session.close()


class TestDailyPnlRepository:
    """DailyPnlRepository のテスト。"""

    def test_upsert_updates_all_fields(self, db_session: Session) -> None:
        """同日 upsert 時に全フィールドが更新される。"""
        repo = DailyPnlRepository(db_session, trading_mode="paper")
        target_date = date(2026, 5, 8)
        first = DailyPnl(
            date=target_date,
            trading_mode="paper",
            realized_pl=Decimal("10.00"),
            unrealized_pl=Decimal("5.00"),
            total_pl=Decimal("15.00"),
            total_assets=Decimal("1000.00"),
            total_trades=1,
            winning_trades=1,
        )
        second = DailyPnl(
            date=target_date,
            trading_mode="paper",
            realized_pl=Decimal("20.00"),
            unrealized_pl=Decimal("7.00"),
            total_pl=Decimal("27.00"),
            total_assets=Decimal("1200.00"),
            total_trades=3,
            winning_trades=2,
        )
        repo.upsert(first)
        updated = repo.upsert(second)

        assert updated.realized_pl == Decimal("20.00")
        assert updated.unrealized_pl == Decimal("7.00")
        assert updated.total_pl == Decimal("27.00")
        assert updated.total_assets == Decimal("1200.00")
        assert updated.total_trades == 3
        assert updated.winning_trades == 2

    def test_get_latest_before_date_returns_previous_record(self, db_session: Session) -> None:
        """指定日より前で最新の日次損益を返す。"""
        repo = DailyPnlRepository(db_session, trading_mode="paper")
        repo.upsert(DailyPnl(date=date(2026, 5, 6), trading_mode="paper"))
        repo.upsert(DailyPnl(date=date(2026, 5, 7), trading_mode="paper"))
        repo.upsert(DailyPnl(date=date(2026, 5, 8), trading_mode="paper"))

        prev = repo.get_latest_before_date(date(2026, 5, 8))
        assert prev is not None
        assert prev.date == date(2026, 5, 7)

    def test_get_latest_before_date_filters_trading_mode(self, db_session: Session) -> None:
        """trading_mode をまたいで前日を誤参照しない。"""
        paper_repo = DailyPnlRepository(db_session, trading_mode="paper")
        live_repo = DailyPnlRepository(db_session, trading_mode="live")
        paper_repo.upsert(DailyPnl(date=date(2026, 5, 7), trading_mode="paper"))
        live_repo.upsert(DailyPnl(date=date(2026, 5, 7), trading_mode="live"))

        prev_paper = paper_repo.get_latest_before_date(date(2026, 5, 8))
        prev_live = live_repo.get_latest_before_date(date(2026, 5, 8))
        assert prev_paper is not None and prev_paper.trading_mode == "paper"
        assert prev_live is not None and prev_live.trading_mode == "live"
