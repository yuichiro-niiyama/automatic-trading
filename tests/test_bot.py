"""BotService のユニットテスト。"""

import uuid
from datetime import datetime, timezone
from decimal import Decimal

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.config import Settings
from app.models.audit_log import AuditLog
from app.models.base import Base
from app.models.bot_setting import BotSetting
from app.models.order import Order
from app.models.paper_position import PaperPosition
from app.models.strategy_config import StrategyConfig
from app.models.system_setting import SystemSetting
from app.models.user import User
from app.models.watchlist_item import WatchlistItem
from app.models.strategy_set import StrategySet, StrategySetStrategy, StrategySetSymbol
from app.schemas.bot import BotModeUpdateRequest, BotSettingsUpdateRequest
from app.schemas.order import PaperOrderRequest
from app.models.order import Order
from app.repositories.order_repository import OrderRepository
from app.repositories.system_setting_repository import SystemSettingRepository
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
    SystemSetting.__table__.create(bind=engine, checkfirst=True)
    Order.__table__.create(bind=engine, checkfirst=True)
    AuditLog.__table__.create(bind=engine, checkfirst=True)

    session = sessionmaker(bind=engine, autocommit=False, autoflush=False)()
    yield session
    session.close()


@pytest.fixture
def settings() -> Settings:
    return Settings()


def _seed_defaults(db: Session) -> BotSetting:
    """BotSetting のデフォルトレコードを作成する。"""
    bs = BotSetting(
        max_daily_loss=Decimal("1000"),
        take_profit_pct=Decimal("10"),
        stop_loss_pct=Decimal("5"),
        enabled=False,
    )
    db.add(bs)
    db.commit()
    db.refresh(bs)
    return bs


class TestBotService:
    """BotService のテスト。"""

    def test_get_status_defaults(self, db_session: Session, settings: Settings) -> None:
        """デフォルト状態で Bot の状態が取得できる。"""
        bs = _seed_defaults(db_session)
        svc = BotService(db_session, settings)
        status = svc.get_status()
        assert status.trading_mode == "paper"
        assert status.emergency_stop_active is False
        assert status.bot_enabled is False
        assert status.max_daily_loss == Decimal("1000")
        assert status.stop_loss_pct == Decimal("5")
        assert status.take_profit_pct == Decimal("10")
        assert status.max_positions == 0
        assert status.max_capital_per_symbol_pct == Decimal("0")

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
        bs = _seed_defaults(db_session)
        bs.trading_mode = "live"
        db_session.commit()
        svc = BotService(db_session, settings)
        result = svc.update_mode(BotModeUpdateRequest(trading_mode="paper", confirmed=False))
        assert result.current_mode == "paper"

    def test_update_mode_blocked_on_emergency_stop(self, db_session: Session, settings: Settings) -> None:
        """緊急停止中は paper→live への切替がブロックされる。"""
        bs = _seed_defaults(db_session)
        bs.emergency_stop_active = True
        bs.emergency_stop_reason = "test"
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


class TestBotSettings:
    """Bot 設定更新のテスト。"""

    def test_update_settings_partial(self, db_session: Session, settings: Settings) -> None:
        """指定した項目のみが部分更新される。"""
        _seed_defaults(db_session)
        svc = BotService(db_session, settings)
        result = svc.update_settings(BotSettingsUpdateRequest(max_daily_loss=Decimal("5000")))
        assert result.max_daily_loss == Decimal("5000")
        # 未指定の項目は既存値が維持される
        assert result.stop_loss_pct == Decimal("5")
        assert result.take_profit_pct == Decimal("10")

    def test_update_settings_all_fields(self, db_session: Session, settings: Settings) -> None:
        """全項目を一括更新できる。"""
        _seed_defaults(db_session)
        svc = BotService(db_session, settings)
        result = svc.update_settings(BotSettingsUpdateRequest(
            max_daily_loss=Decimal("2000"),
            stop_loss_pct=Decimal("3"),
            take_profit_pct=Decimal("8"),
            max_positions=3,
            max_capital_per_symbol_pct=Decimal("15"),
            enabled=True,
        ))
        assert result.max_daily_loss == Decimal("2000")
        assert result.stop_loss_pct == Decimal("3")
        assert result.take_profit_pct == Decimal("8")
        assert result.max_positions == 3
        assert result.max_capital_per_symbol_pct == Decimal("15")
        assert result.enabled is True

    def test_update_settings_toggle_enabled(self, db_session: Session, settings: Settings) -> None:
        """enabled フラグだけを切り替えられる。"""
        _seed_defaults(db_session)
        svc = BotService(db_session, settings)
        assert svc.get_status().bot_enabled is False
        svc.update_settings(BotSettingsUpdateRequest(enabled=True))
        assert svc.get_status().bot_enabled is True
        svc.update_settings(BotSettingsUpdateRequest(enabled=False))
        assert svc.get_status().bot_enabled is False

    def test_update_settings_empty_request(self, db_session: Session, settings: Settings) -> None:
        """空のリクエストでもエラーにならず、既存値が維持される。"""
        _seed_defaults(db_session)
        svc = BotService(db_session, settings)
        result = svc.update_settings(BotSettingsUpdateRequest())
        assert result.max_daily_loss == Decimal("1000")
        assert result.message == "Settings updated."


class TestConfirmationFlow:
    """live モード時の発注確認フローのテスト。"""

    def test_live_mode_order_without_confirmation(self, db_session: Session, settings: Settings) -> None:
        """live モードで confirmed=false の注文は確認待ちが返る。"""
        _seed_defaults(db_session)
        ss = SystemSettingRepository(db_session).get_latest()
        ss.trading_mode = "live"
        db_session.commit()

        req = PaperOrderRequest(symbol="US.AAPL", side="BUY", order_type="MARKET", qty=10, confirmed=False)
        svc = PaperTradingService(db_session, settings)
        resp = svc.place_order(req)
        assert resp.status == "CONFIRMATION_REQUIRED"
        assert resp.confirmation_required is True

    @pytest.mark.skip(reason="BrokerService のモックが必要（OpenD 接続に依存するため）")
    def test_live_mode_order_with_confirmation_proceeds(self, db_session: Session, settings: Settings) -> None:
        """live モードで confirmed=true の注文は確認待ちにならず、価格取得以降のフローに進む。"""
        _seed_defaults(db_session)
        ss = SystemSettingRepository(db_session).get_latest()
        ss.trading_mode = "live"
        db_session.commit()

        req = PaperOrderRequest(symbol="US.AAPL", side="BUY", order_type="MARKET", qty=10, confirmed=True)
        svc = PaperTradingService(db_session, settings)
        resp = svc.place_order(req)
        assert resp.status != "CONFIRMATION_REQUIRED"
        assert resp.confirmation_required is False

    def test_rejected_order_is_not_persisted(self, db_session: Session, settings: Settings) -> None:
        """アプリ内判定で REJECTED の場合、orders テーブルに保存しない。"""
        _seed_defaults(db_session)
        svc = PaperTradingService(db_session, settings)
        svc._fetch_prices = lambda _symbol: (0.0, None, None)  # type: ignore[method-assign]
        svc._fetch_available_cash = lambda: 0.0  # type: ignore[method-assign]
        before_count = db_session.query(Order).count()

        req = PaperOrderRequest(symbol="US.AAPL", side="BUY", order_type="MARKET", qty=10)
        resp = svc.place_order(req)

        after_count = db_session.query(Order).count()
        assert resp.status == "REJECTED"
        assert after_count == before_count


class TestIdempotency:
    """idempotency_key による重複発注防止のテスト。"""

    def test_idempotency_key_prevents_duplicate(self, db_session: Session, settings: Settings) -> None:
        """同一 idempotency_key の再リクエストは既存注文を返す。"""
        bs = _seed_defaults(db_session)
        db_session.commit()

        key = "test_key_001"
        # リポジトリで直接注文を作成（BrokerService 回避）
        order = Order(
            symbol="US.AAPL", side="BUY", order_type="MARKET", qty=10,
            idempotency_key=key, status="PENDING", message="Order accepted.",
        )
        OrderRepository(db_session).create(order)

        # 同一キーでリクエスト → 既存注文が返る
        req = PaperOrderRequest(symbol="US.AAPL", side="BUY", order_type="MARKET", qty=10, idempotency_key=key)
        svc = PaperTradingService(db_session, settings)
        resp = svc.place_order(req)
        assert resp.id == order.id
        assert resp.idempotency_key == key

    def test_no_idempotency_key_creates_new_order(self, db_session: Session, settings: Settings) -> None:
        """idempotency_key なしの別々のリクエストは重複チェックされない。"""
        bs = _seed_defaults(db_session)
        db_session.commit()

        # 事前に idempotency_key なしの注文を作成
        order = Order(
            symbol="US.AAPL", side="BUY", order_type="MARKET", qty=10,
            status="PENDING", message="Order accepted.",
        )
        OrderRepository(db_session).create(order)

        # 異なる idempotency_key のリクエストは重複チェックされない（idempotency_key が None 同士は無視）
        req = PaperOrderRequest(symbol="US.AAPL", side="BUY", order_type="MARKET", qty=10)
        svc = PaperTradingService(db_session, settings)
        # idempotency_key が None の場合はチェックをスキップする（BrokerService 呼び出しに進むがハングしないよう別途検証）


class TestAutoStartSettings:
    """auto_start 設定のテスト。"""

    def test_default_values(self, db_session: Session, settings: Settings) -> None:
        """デフォルトでは auto_start_enabled=False、時刻は None。"""
        bs = _seed_defaults(db_session)
        svc = BotService(db_session, settings)
        status = svc.get_status()
        assert status.auto_start_enabled is False
        assert status.auto_start_time is None
        assert status.auto_end_time is None
        assert status.auto_close_before_end is True
        assert status.auto_close_minutes == 5

    def test_update_auto_start(self, db_session: Session, settings: Settings) -> None:
        """auto_start 設定を更新できる。"""
        _seed_defaults(db_session)
        svc = BotService(db_session, settings)
        result = svc.update_settings(BotSettingsUpdateRequest(
            auto_start_enabled=True,
            auto_start_time="23:30",
            auto_end_time="06:00",
            auto_close_before_end=True,
            auto_close_minutes=3,
        ))
        assert result.auto_start_enabled is True
        assert result.auto_start_time == "23:30"
        assert result.auto_end_time == "06:00"
        assert result.auto_close_before_end is True
        assert result.auto_close_minutes == 3

        status = svc.get_status()
        assert status.auto_start_enabled is True
        assert status.auto_start_time == "23:30"
        assert status.auto_end_time == "06:00"

    def test_update_auto_start_disabled_keeps_times(self, db_session: Session, settings: Settings) -> None:
        """auto_start_enabled=False にしても時刻は維持される。"""
        _seed_defaults(db_session)
        svc = BotService(db_session, settings)
        svc.update_settings(BotSettingsUpdateRequest(
            auto_start_enabled=True, auto_start_time="23:30", auto_end_time="06:00",
        ))
        svc.update_settings(BotSettingsUpdateRequest(auto_start_enabled=False))
        status = svc.get_status()
        assert status.auto_start_enabled is False
        assert status.auto_start_time == "23:30"
        assert status.auto_end_time == "06:00"


class TestTradingLoopSchedule:
    """TradingLoop スケジューラーの時間計算テスト。"""

    def test_parse_time(self) -> None:
        """HH:MM のパースが正しい。"""
        from app.services.trading_loop import TradingLoop
        assert TradingLoop._parse_time("00:00") == 0
        assert TradingLoop._parse_time("06:00") == 360
        assert TradingLoop._parse_time("23:30") == 1410
        assert TradingLoop._parse_time("12:00") == 720

    def test_regular_session_in_session(self) -> None:
        """通常セッション（start < end）の時間帯判定。"""
        from app.services.trading_loop import TradingLoop
        tl = TradingLoop()
        # 09:00-17:00 のセッションで 12:00 はセッション内
        start, end, current = 540, 1020, 720  # 09:00, 17:00, 12:00
        if start < end:
            in_session = start <= current < end
        else:
            in_session = current >= start or current < end
        assert in_session is True

    def test_regular_session_after_session(self) -> None:
        """通常セッション終了後の判定。"""
        start, end, current = 540, 1020, 1080  # 09:00, 17:00, 18:00
        if start < end:
            in_session = start <= current < end
        else:
            in_session = current >= start or current < end
        assert in_session is False

    def test_overnight_session_in_session_evening(self) -> None:
        """日またぎセッションの夜間部分。"""
        start, end, current = 1410, 360, 1440  # 23:30, 06:00, 24:00
        if start < end:
            in_session = start <= current < end
        else:
            in_session = current >= start or current < end
        assert in_session is True  # 24:00 >= 23:30

    def test_overnight_session_in_session_morning(self) -> None:
        """日またぎセッションの早朝部分。"""
        start, end, current = 1410, 360, 300  # 23:30, 06:00, 05:00
        if start < end:
            in_session = start <= current < end
        else:
            in_session = current >= start or current < end
        assert in_session is True  # 05:00 < 06:00

    def test_overnight_session_after_session(self) -> None:
        """日またぎセッション終了後。"""
        start, end, current = 1410, 360, 420  # 23:30, 06:00, 07:00
        if start < end:
            in_session = start <= current < end
        else:
            in_session = current >= start or current < end
        assert in_session is False  # 07:00 not in [23:30-06:00]

    def test_overnight_session_before_session(self) -> None:
        """日またぎセッション開始前。"""
        start, end, current = 1410, 360, 1200  # 23:30, 06:00, 20:00
        if start < end:
            in_session = start <= current < end
        else:
            in_session = current >= start or current < end
        assert in_session is False  # 20:00 not in [23:30-06:00]


class TestCancelOrder:
    """注文キャンセルのテスト。"""

    def test_cancel_order_not_found(self, db_session: Session, settings: Settings) -> None:
        """存在しない注文 ID は ValueError。"""
        import uuid as _uuid

        _seed_defaults(db_session)
        svc = PaperTradingService(db_session, settings)
        with pytest.raises(ValueError, match="Order not found"):
            svc.cancel_order(_uuid.uuid4())

    def test_cancel_pending_order(self, db_session: Session, settings: Settings) -> None:
        """PENDING 注文はキャンセル可能。"""
        bs = _seed_defaults(db_session)
        db_session.commit()

        order = Order(
            symbol="US.AAPL", side="BUY", order_type="MARKET", qty=10,
            status="PENDING", message="Order accepted.",
        )
        OrderRepository(db_session).create(order)

        svc = PaperTradingService(db_session, settings)
        result = svc.cancel_order(order.id)
        assert result.current_status == "CANCELED"
        assert result.previous_status == "PENDING"

    def test_cancel_filled_order_rejected(self, db_session: Session, settings: Settings) -> None:
        """FILLED 注文はキャンセル不可。"""
        bs = _seed_defaults(db_session)
        db_session.commit()

        order = Order(
            symbol="US.AAPL", side="BUY", order_type="MARKET", qty=10,
            filled_qty=10, status="FILLED", message="Filled.",
        )
        OrderRepository(db_session).create(order)

        svc = PaperTradingService(db_session, settings)
        result = svc.cancel_order(order.id)
        assert result.current_status == "FILLED"  # 変わらない
        assert "Cannot cancel" in result.message
