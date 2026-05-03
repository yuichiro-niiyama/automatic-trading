"""BotService のユニットテスト。"""

import uuid
from datetime import datetime, timezone
from decimal import Decimal

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.config import Settings
from app.models.base import Base
from app.models.bot_setting import BotSetting
from app.models.order import Order
from app.models.risk_state import RiskState
from app.schemas.bot import BotModeUpdateRequest
from app.schemas.order import PaperOrderRequest
from app.services.bot_service import BotService
from app.services.paper_trading_service import PaperTradingService
from app.services.risk_service import RiskService


@pytest.fixture
def db_session() -> Session:
    """SQLite インメモリ DB のセッションを生成し、必要なテーブルのみ作成する。"""
    engine = create_engine(
        "sqlite+pysqlite:///:memory:",
        future=True,
        poolclass=StaticPool,
        connect_args={"check_same_thread": False},
    )
    BotSetting.__table__.create(bind=engine, checkfirst=True)
    RiskState.__table__.create(bind=engine, checkfirst=True)
    Order.__table__.create(bind=engine, checkfirst=True)

    session = sessionmaker(bind=engine, autocommit=False, autoflush=False)()
    yield session
    session.close()


@pytest.fixture
def settings() -> Settings:
    return Settings()


def _seed_defaults(db: Session) -> tuple[BotSetting, RiskState]:
    """BotSetting と RiskState のデフォルトレコードを作成する。"""
    bs = BotSetting(
        max_daily_loss=Decimal("1000"),
        take_profit_pct=Decimal("10"),
        stop_loss_pct=Decimal("5"),
        trading_mode="paper",
        enabled=False,
    )
    db.add(bs)
    rs = RiskState(emergency_stop_active=False)
    db.add(rs)
    db.commit()
    db.refresh(bs)
    db.refresh(rs)
    return bs, rs


class TestBotService:
    """BotService のテスト。"""

    def test_get_status_defaults(self, db_session: Session, settings: Settings) -> None:
        """デフォルト状態で Bot の状態が取得できる。"""
        bs, rs = _seed_defaults(db_session)
        svc = BotService(db_session, settings)
        status = svc.get_status()
        assert status.trading_mode == "paper"
        assert status.emergency_stop_active is False
        assert status.bot_enabled is False
        assert status.max_daily_loss == Decimal("1000")

    def test_update_mode_paper_to_live_without_confirmation(self, db_session: Session, settings: Settings) -> None:
        """paper→live で confirmed=false の場合、確認待ちが返る。"""
        _seed_defaults(db_session)
        svc = BotService(db_session, settings)
        result = svc.update_mode(BotModeUpdateRequest(trading_mode="live", confirmed=False))
        assert result.current_mode == "paper"
        assert result.requires_confirmation is True

    def test_update_mode_paper_to_live_with_confirmation(self, db_session: Session, settings: Settings) -> None:
        """paper→live で confirmed=true の場合、切り替わる。"""
        _seed_defaults(db_session)
        svc = BotService(db_session, settings)
        result = svc.update_mode(BotModeUpdateRequest(trading_mode="live", confirmed=True))
        assert result.current_mode == "live"
        assert result.previous_mode == "paper"

    def test_update_mode_live_to_paper_always_allowed(self, db_session: Session, settings: Settings) -> None:
        """live→paper は確認不要で切り替わる。"""
        bs, rs = _seed_defaults(db_session)
        bs.trading_mode = "live"
        db_session.commit()
        svc = BotService(db_session, settings)
        result = svc.update_mode(BotModeUpdateRequest(trading_mode="paper", confirmed=False))
        assert result.current_mode == "paper"

    def test_update_mode_blocked_on_emergency_stop(self, db_session: Session, settings: Settings) -> None:
        """緊急停止中は paper→live への切替がブロックされる。"""
        bs, rs = _seed_defaults(db_session)
        rs.emergency_stop_active = True
        rs.emergency_stop_reason = "test"
        db_session.commit()
        svc = BotService(db_session, settings)
        result = svc.update_mode(BotModeUpdateRequest(trading_mode="live", confirmed=True))
        assert result.current_mode == "paper"
        assert "emergency stop" in result.message.lower()

    def test_update_mode_same_mode(self, db_session: Session, settings: Settings) -> None:
        """同じモードへの切り替えは何も変わらない。"""
        _seed_defaults(db_session)
        svc = BotService(db_session, settings)
        result = svc.update_mode(BotModeUpdateRequest(trading_mode="paper", confirmed=False))
        assert result.current_mode == "paper"
        assert "Already in" in result.message


class TestConfirmationFlow:
    """live モード時の発注確認フローのテスト。"""

    def test_live_mode_order_without_confirmation(self, db_session: Session, settings: Settings) -> None:
        """live モードで confirmed=false の注文は確認待ちが返る。"""
        bs, rs = _seed_defaults(db_session)
        bs.trading_mode = "live"
        db_session.commit()

        req = PaperOrderRequest(symbol="US.AAPL", side="BUY", order_type="MARKET", qty=10, confirmed=False)
        svc = PaperTradingService(db_session, settings)
        resp = svc.place_order(req)
        assert resp.status == "CONFIRMATION_REQUIRED"
        assert resp.confirmation_required is True

    @pytest.mark.skip(reason="BrokerService のモックが必要（OpenD 接続に依存するため）")
    def test_live_mode_order_with_confirmation_proceeds(self, db_session: Session, settings: Settings) -> None:
        """live モードで confirmed=true の注文は確認待ちにならず、価格取得以降のフローに進む。"""
        bs, rs = _seed_defaults(db_session)
        bs.trading_mode = "live"
        db_session.commit()

        req = PaperOrderRequest(symbol="US.AAPL", side="BUY", order_type="MARKET", qty=10, confirmed=True)
        svc = PaperTradingService(db_session, settings)
        resp = svc.place_order(req)
        assert resp.status != "CONFIRMATION_REQUIRED"
        assert resp.confirmation_required is False
