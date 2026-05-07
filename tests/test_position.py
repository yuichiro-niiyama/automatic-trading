"""PaperPositionRepository のユニットテスト。"""

from decimal import Decimal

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
    """PaperPositionRepository のテスト。"""

    def test_upsert_creates_new_position(self, db_session: Session) -> None:
        """新規ポジションが作成される。"""
        repo = PaperPositionRepository(db_session)
        pos = repo.upsert("US.AAPL", 10, Decimal("150.0000"))
        assert pos.symbol == "US.AAPL"
        assert pos.qty == 10
        assert pos.avg_cost_price == Decimal("150.0000")

    def test_upsert_buy_adds_to_position(self, db_session: Session) -> None:
        """買い増しで平均取得単価が加重平均で再計算される。"""
        repo = PaperPositionRepository(db_session)
        repo.upsert("US.AAPL", 10, Decimal("100.0000"))  # qty=10, avg=100
        pos = repo.upsert("US.AAPL", 10, Decimal("200.0000"))  # qty=20, avg=(100*10+200*10)/20=150
        assert pos.qty == 20
        assert pos.avg_cost_price == Decimal("150.0000")

    def test_upsert_sell_preserves_avg_cost(self, db_session: Session) -> None:
        """一部売却時は平均取得単価が変わらない（原価は売却価格ではなく avg_cost で減算される）。"""
        repo = PaperPositionRepository(db_session)
        repo.upsert("US.AAPL", 20, Decimal("100.0000"))  # qty=20, avg=100
        pos = repo.upsert("US.AAPL", -10, Decimal("150.0000"))  # 10株売却@150、avgは100のまま
        assert pos.qty == 10
        assert pos.avg_cost_price == Decimal("100.0000")

    def test_upsert_sell_to_zero_resets_avg(self, db_session: Session) -> None:
        """全株売却で avg_cost_price が 0 になる。"""
        repo = PaperPositionRepository(db_session)
        repo.upsert("US.AAPL", 10, Decimal("100.0000"))
        pos = repo.upsert("US.AAPL", -10, Decimal("150.0000"))  # 全株売却
        assert pos.qty == 0
        assert pos.avg_cost_price == Decimal("0")

    def test_upsert_buy_sell_buy_sequence(self, db_session: Session) -> None:
        """買い→売り→買い のシーケンスで正しく計算される。"""
        repo = PaperPositionRepository(db_session)

        # 1. 20株 @ 100 購入
        pos = repo.upsert("US.NVDA", 20, Decimal("100.0000"))
        assert pos.qty == 20
        assert pos.avg_cost_price == Decimal("100.0000")

        # 2. 10株 @ 110 売却（avg は 100 のまま）
        pos = repo.upsert("US.NVDA", -10, Decimal("110.0000"))
        assert pos.qty == 10
        assert pos.avg_cost_price == Decimal("100.0000")

        # 3. 10株 @ 120 買い増し（avg = (100*10 + 120*10) / 20 = 110）
        pos = repo.upsert("US.NVDA", 10, Decimal("120.0000"))
        assert pos.qty == 20
        assert pos.avg_cost_price == Decimal("110.0000")

    def test_get_all_excludes_zero_qty(self, db_session: Session) -> None:
        """qty=0 のポジションは get_all で返されない。"""
        repo = PaperPositionRepository(db_session)
        repo.upsert("US.AAPL", 10, Decimal("100.0000"))
        repo.upsert("US.AAPL", -10, Decimal("110.0000"))  # qty=0
        repo.upsert("US.MSFT", 5, Decimal("300.0000"))

        positions = repo.get_all()
        assert len(positions) == 1
        assert positions[0].symbol == "US.MSFT"

    def test_get_by_symbol(self, db_session: Session) -> None:
        """銘柄コードでポジションを取得できる。"""
        repo = PaperPositionRepository(db_session)
        repo.upsert("US.AAPL", 10, Decimal("150.0000"))

        pos = repo.get_by_symbol("US.AAPL")
        assert pos is not None
        assert pos.qty == 10

        assert repo.get_by_symbol("US.MSFT") is None


class TestSetPosition:
    """set_position / remove_position のテスト。"""

    def test_set_position_creates_new(self, db_session: Session) -> None:
        """新規ポジションが作成される。"""
        repo = PaperPositionRepository(db_session)
        pos = repo.set_position("US.NVDA", 10, Decimal("121.50"))
        assert pos.symbol == "US.NVDA"
        assert pos.qty == 10
        assert pos.avg_cost_price == Decimal("121.50")

    def test_set_position_overwrites_existing(self, db_session: Session) -> None:
        """既存ポジションが上書きされる（増分ではない）。"""
        repo = PaperPositionRepository(db_session)
        repo.set_position("US.NVDA", 20, Decimal("121.50"))
        pos = repo.set_position("US.NVDA", 15, Decimal("133.33"))
        assert pos.qty == 15
        assert pos.avg_cost_price == Decimal("133.33")

    def test_set_position_allows_zero_qty(self, db_session: Session) -> None:
        """qty=0 も設定可能。"""
        repo = PaperPositionRepository(db_session)
        pos = repo.set_position("US.NVDA", 0, Decimal("0"))
        assert pos.qty == 0

    def test_remove_position_zeros_out(self, db_session: Session) -> None:
        """既存ポジションがゼロクリアされる。"""
        repo = PaperPositionRepository(db_session)
        repo.set_position("US.NVDA", 10, Decimal("121.50"))
        pos = repo.remove_position("US.NVDA")
        assert pos is not None
        assert pos.qty == 0
        assert pos.avg_cost_price == Decimal("0")
        # get_all に含まれない
        assert len(repo.get_all()) == 0

    def test_remove_position_returns_none_for_missing(self, db_session: Session) -> None:
        """存在しないシンボルは None が返る。"""
        repo = PaperPositionRepository(db_session)
        assert repo.remove_position("US.NONE") is None


class TestAutoTradeToggle:
    """自動売買対象フラグのテスト。"""

    def test_set_auto_trade_enabled_updates_existing_position(self, db_session: Session) -> None:
        """既存ポジションの自動売買対象フラグを更新できる。"""
        repo = PaperPositionRepository(db_session)
        repo.set_position("US.AAPL", 10, Decimal("100"))

        pos = repo.set_auto_trade_enabled("US.AAPL", False)
        assert pos.auto_trade_enabled is False

    def test_set_auto_trade_enabled_creates_placeholder_row(self, db_session: Session) -> None:
        """未登録銘柄でも設定行を作成できる。"""
        repo = PaperPositionRepository(db_session)

        pos = repo.set_auto_trade_enabled("US.MSFT", False)
        assert pos.symbol == "US.MSFT"
        assert pos.qty == 0
        assert pos.avg_cost_price == Decimal("0")
        assert pos.auto_trade_enabled is False

    def test_get_auto_trade_disabled_symbols_returns_only_disabled(self, db_session: Session) -> None:
        """自動売買対象外銘柄のみ返す。"""
        repo = PaperPositionRepository(db_session)
        repo.set_position("US.AAPL", 10, Decimal("100"))
        repo.set_position("US.MSFT", 5, Decimal("200"))
        repo.set_auto_trade_enabled("US.MSFT", False)

        disabled = repo.get_auto_trade_disabled_symbols()
        assert disabled == {"US.MSFT"}
