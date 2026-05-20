"""PaperPositionRepository のユニットテスト。"""

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.models.paper_position import PaperPosition
from app.repositories.paper_position_repository import PaperPositionRepository


@pytest.fixture
def db_session() -> Session:
    """SQLite インメモリ DB のセッションを生成する。"""
    engine = create_engine(
        "sqlite+pysqlite:///:memory:",
        future=True,
        poolclass=StaticPool,
        connect_args={"check_same_thread": False},
    )
    PaperPosition.__table__.create(bind=engine, checkfirst=True)

    session = sessionmaker(bind=engine, autocommit=False, autoflush=False)()
    yield session
    session.close()


class TestPaperPositionRepository:
    """PaperPositionRepository（auto_trade フラグ）のテスト。"""

    def test_ensure_symbol_creates_flag_row(self, db_session: Session) -> None:
        """銘柄フラグ行が新規作成される。"""
        repo = PaperPositionRepository(db_session)
        pos = repo.ensure_symbol("US.AAPL")
        assert pos.symbol == "US.AAPL"
        assert pos.auto_trade_enabled is True
        assert pos.trading_mode == "paper"

    def test_ensure_symbol_is_idempotent(self, db_session: Session) -> None:
        """同一銘柄の ensure は既存行を返す。"""
        repo = PaperPositionRepository(db_session)
        first = repo.ensure_symbol("US.AAPL")
        second = repo.ensure_symbol("US.AAPL")
        assert first.id == second.id

    def test_set_auto_trade_enabled_updates_flag(self, db_session: Session) -> None:
        """auto_trade フラグを更新できる。"""
        repo = PaperPositionRepository(db_session)
        repo.ensure_symbol("US.AAPL")
        pos = repo.set_auto_trade_enabled("US.AAPL", False)
        assert pos.auto_trade_enabled is False

    def test_set_auto_trade_enabled_creates_missing_row(self, db_session: Session) -> None:
        """未登録銘柄でもフラグ行を作成して更新できる。"""
        repo = PaperPositionRepository(db_session)
        pos = repo.set_auto_trade_enabled("US.MSFT", False)
        assert pos.symbol == "US.MSFT"
        assert pos.auto_trade_enabled is False

    def test_get_auto_trade_disabled_symbols(self, db_session: Session) -> None:
        """無効化された銘柄集合を返す。"""
        repo = PaperPositionRepository(db_session)
        repo.set_auto_trade_enabled("US.AAPL", True)
        repo.set_auto_trade_enabled("US.MSFT", False)
        repo.set_auto_trade_enabled("US.NVDA", False)

        disabled = repo.get_auto_trade_disabled_symbols()
        assert disabled == {"US.MSFT", "US.NVDA"}

    def test_get_all_returns_mode_scoped_rows(self, db_session: Session) -> None:
        """trading_mode でスコープされた全行を返す。"""
        repo = PaperPositionRepository(db_session)
        repo.ensure_symbol("US.AAPL")
        repo.ensure_symbol("US.MSFT")

        positions = repo.get_all()
        assert len(positions) == 2
        assert {p.symbol for p in positions} == {"US.AAPL", "US.MSFT"}

    def test_get_by_symbol(self, db_session: Session) -> None:
        """銘柄コードでフラグ行を取得できる。"""
        repo = PaperPositionRepository(db_session)
        repo.ensure_symbol("US.AAPL")

        pos = repo.get_by_symbol("US.AAPL")
        assert pos is not None
        assert pos.symbol == "US.AAPL"

        assert repo.get_by_symbol("US.MSFT") is None

    def test_trading_mode_isolation(self, db_session: Session) -> None:
        """paper / live でフラグ行が分離される。"""
        paper_repo = PaperPositionRepository(db_session, trading_mode="paper")
        live_repo = PaperPositionRepository(db_session, trading_mode="live")

        paper_repo.set_auto_trade_enabled("US.AAPL", False)
        live_repo.set_auto_trade_enabled("US.AAPL", True)

        assert paper_repo.get_by_symbol("US.AAPL") is not None
        assert live_repo.get_by_symbol("US.AAPL") is not None
        assert paper_repo.get_by_symbol("US.AAPL").auto_trade_enabled is False
        assert live_repo.get_by_symbol("US.AAPL").auto_trade_enabled is True
