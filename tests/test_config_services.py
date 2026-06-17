"""設定系 Service（Watchlist / StrategyConfig / StrategySet）のユニットテスト。"""

import uuid

import pytest
from sqlalchemy import JSON, create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.models.strategy_config import StrategyConfig
from app.models.strategy_set import StrategySet, StrategySetStrategy, StrategySetSymbol
from app.models.watchlist_item import WatchlistItem
from app.schemas.strategy import StrategyConfigCreate, StrategyConfigUpdate
from app.schemas.strategy_set import StrategySetCreate, StrategySetUpdate
from app.schemas.watchlist import WatchlistItemCreate
from app.services.config.strategy import StrategyConfigService
from app.services.config.strategy_set import StrategySetNotFoundError, StrategySetService
from app.services.config.watchlist import WatchlistDuplicateSymbolError, WatchlistService


@pytest.fixture
def db_session() -> Session:
    """SQLite 用に JSONB を JSON に差し替え、必要テーブルのみ作成する。"""
    engine = create_engine(
        "sqlite+pysqlite:///:memory:",
        future=True,
        poolclass=StaticPool,
        connect_args={"check_same_thread": False},
    )
    StrategyConfig.__table__.c.parameters.type = JSON()
    WatchlistItem.__table__.create(bind=engine, checkfirst=True)
    StrategyConfig.__table__.create(bind=engine, checkfirst=True)
    StrategySet.__table__.create(bind=engine, checkfirst=True)
    StrategySetStrategy.__table__.create(bind=engine, checkfirst=True)
    StrategySetSymbol.__table__.create(bind=engine, checkfirst=True)

    session = sessionmaker(bind=engine, autocommit=False, autoflush=False)()
    yield session
    session.close()


class TestWatchlistService:
    """WatchlistService のテスト。"""

    def test_list_all_empty(self, db_session: Session) -> None:
        """登録がない場合は空リストを返す。"""
        assert WatchlistService(db_session).list_all() == []

    def test_create_and_delete(self, db_session: Session) -> None:
        """監視銘柄の登録と削除ができる。"""
        svc = WatchlistService(db_session)
        item = svc.create(WatchlistItemCreate(symbol="US.AAPL", name="Apple", market="US"))
        assert item.symbol == "US.AAPL"
        assert len(svc.list_all()) == 1
        assert svc.delete(item.id) is True
        assert svc.list_all() == []

    def test_create_duplicate_raises(self, db_session: Session) -> None:
        """同一シンボルの重複登録で WatchlistDuplicateSymbolError が送出される。"""
        svc = WatchlistService(db_session)
        svc.create(WatchlistItemCreate(symbol="US.MSFT", name="Microsoft", market="US"))
        with pytest.raises(WatchlistDuplicateSymbolError):
            svc.create(WatchlistItemCreate(symbol="US.MSFT", name="Microsoft", market="US"))

    def test_delete_missing_returns_false(self, db_session: Session) -> None:
        """存在しない ID の削除は False を返す。"""
        assert WatchlistService(db_session).delete(uuid.uuid4()) is False


class TestStrategyConfigService:
    """StrategyConfigService のテスト。"""

    def test_create_and_list(self, db_session: Session) -> None:
        """戦略設定の登録と一覧取得ができる。"""
        svc = StrategyConfigService(db_session)
        config = svc.create(
            StrategyConfigCreate(name="RSI", strategy_type="rsi_reversal", parameters={"period": 14}),
        )
        assert config.name == "RSI"
        assert len(svc.list_all()) == 1

    def test_update_missing_returns_none(self, db_session: Session) -> None:
        """存在しない ID の更新は None を返す。"""
        result = StrategyConfigService(db_session).update(uuid.uuid4(), StrategyConfigUpdate(name="x"))
        assert result is None

    def test_delete_missing_returns_false(self, db_session: Session) -> None:
        """存在しない ID の削除は False を返す。"""
        assert StrategyConfigService(db_session).delete(uuid.uuid4()) is False


class TestStrategySetService:
    """StrategySetService のテスト。"""

    def test_create_and_get_detail(self, db_session: Session) -> None:
        """戦略セットの作成と詳細取得ができる。"""
        svc = StrategySetService(db_session)
        created = svc.create(StrategySetCreate(name="daytrade", description="test"))
        detail = svc.get_detail(created["id"])
        assert detail is not None
        assert detail["name"] == "daytrade"
        assert detail["strategies"] == []
        assert detail["symbols"] == []

    def test_get_detail_missing_returns_none(self, db_session: Session) -> None:
        """存在しないセットの詳細は None を返す。"""
        assert StrategySetService(db_session).get_detail(uuid.uuid4()) is None

    def test_activate_missing_raises(self, db_session: Session) -> None:
        """存在しないセットの有効化は StrategySetNotFoundError を送出する。"""
        with pytest.raises(StrategySetNotFoundError):
            StrategySetService(db_session).activate(uuid.uuid4())

    def test_update_and_delete(self, db_session: Session) -> None:
        """戦略セットの更新と削除ができる。"""
        svc = StrategySetService(db_session)
        created = svc.create(StrategySetCreate(name="old", description=""))
        updated = svc.update(created["id"], StrategySetUpdate(name="new"))
        assert updated is not None
        assert updated["name"] == "new"
        assert svc.delete(created["id"]) is True
        assert svc.get_detail(created["id"]) is None
