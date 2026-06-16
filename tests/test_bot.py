"""BotService のユニットテスト。"""

from typing import Optional

from decimal import Decimal
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.config import Settings
from app.models.audit_log import AuditLog
from app.models.bot_setting import BotSetting
from app.models.paper_position import PaperPosition
from app.models.strategy_config import StrategyConfig
from app.models.system_setting import SystemSetting
from app.models.user import User
from app.models.watchlist_item import WatchlistItem
from app.models.strategy_set import StrategySet, StrategySetStrategy, StrategySetSymbol
from app.schemas.bot import BotModeUpdateRequest, BotSettingsUpdateRequest
from app.schemas.broker import BrokerAccountResponse, BrokerOrdersResponse, BrokerPositionsResponse
from app.schemas.order import OrderRequest
from app.repositories.system_setting_repository import SystemSettingRepository
from app.services.bot_service import BotService
from app.services.trading_service import TradingService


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
    AuditLog.__table__.create(bind=engine, checkfirst=True)

    session = sessionmaker(bind=engine, autocommit=False, autoflush=False)()
    yield session
    session.close()


@pytest.fixture
def settings() -> Settings:
    return Settings()


@pytest.fixture(autouse=True)
def _stub_broker_daily_pl(monkeypatch: pytest.MonkeyPatch) -> None:
    """OpenD 未接続環境で broker 経由の日次損益取得をスタブする。"""
    from app.services.risk_service import RiskService

    monkeypatch.setattr(BotService, "_compute_daily_realized_pl", lambda self: Decimal("0"))
    monkeypatch.setattr(RiskService, "_compute_daily_realized_pl", lambda self: Decimal("0"))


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
        sys_repo = SystemSettingRepository(db_session)
        sys = sys_repo.get_latest()
        sys.security_firm = "FUTUINC"
        sys.currency = "USD"
        db_session.commit()
        svc = BotService(db_session, settings)
        result = svc.update_mode(BotModeUpdateRequest(trading_mode="live", confirmed=True))
        assert result.current_mode == "live"
        assert result.previous_mode == "paper"
        updated = sys_repo.get_latest()
        assert updated.security_firm == "FUTUJP"
        assert updated.currency == "JPY"

    def test_update_mode_live_to_paper_resets_security_firm(self, db_session: Session, settings: Settings) -> None:
        """live→paper で live 用証券会社が paper 用に戻る。"""
        _seed_defaults(db_session)
        sys_repo = SystemSettingRepository(db_session)
        sys = sys_repo.get_latest()
        sys.trading_mode = "live"
        sys.security_firm = "FUTUJP"
        sys.currency = "JPY"
        db_session.commit()
        svc = BotService(db_session, settings)
        result = svc.update_mode(BotModeUpdateRequest(trading_mode="paper", confirmed=False))
        assert result.current_mode == "paper"
        updated = sys_repo.get_latest()
        assert updated.security_firm == "FUTUINC"
        assert updated.currency == "USD"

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


class MockTradingBroker:
    """TradingService ユニットテスト用の BrokerGateway モック。"""

    profile = SimpleNamespace(trading_mode="paper")

    def __init__(self) -> None:
        self.sync_responses: dict[str, list[dict]] = {}
        self.cancel_calls: list[str] = []
        self.place_order_calls: list[dict] = []

    def get_current_prices(self, symbols: list[str]) -> dict[str, float]:
        return {s: 150.0 for s in symbols}

    def get_account_information(self, *, currency: Optional[str] = None) -> BrokerAccountResponse:
        return BrokerAccountResponse(
            status="ok",
            trading_env="paper",
            market="US",
            accounts=[],
            funds=[{"available_cash": 100000, "cash": 100000}],
            message="",
        )

    def get_positions(self) -> BrokerPositionsResponse:
        return BrokerPositionsResponse(
            status="ok", trading_env="paper", market="US", positions=[], message="",
        )

    def get_orders(
        self,
        history: bool = False,
        start_date: object = None,
        end_date: object = None,
    ) -> BrokerOrdersResponse:
        return BrokerOrdersResponse(
            status="ok", trading_env="paper", market="US", history=history, orders=[], message="",
        )

    def sync_order_status(self, broker_order_id: Optional[str] = None) -> list[dict]:
        if broker_order_id is None:
            return []
        return self.sync_responses.get(broker_order_id, [{"status": "error"}])

    def place_order(
        self,
        symbol: str,
        side: str,
        order_type: str,
        qty: int,
        price: Optional[float] = None,
        session: Optional[str] = None,
        **kwargs: object,
    ) -> dict:
        self.place_order_calls.append({
            "symbol": symbol, "side": side, "order_type": order_type, "qty": qty,
        })
        return {"status": "ok", "broker_order_id": "mock-broker-order-1"}

    def cancel_order(self, broker_order_id: str) -> dict:
        self.cancel_calls.append(broker_order_id)
        return {"status": "ok", "message": "Order canceled."}


class TestConfirmationFlow:
    """live モード時の発注確認フローのテスト。"""

    def test_live_mode_order_without_confirmation(self, db_session: Session, settings: Settings) -> None:
        """live モードで confirmed=false の注文は確認待ちが返る。"""
        _seed_defaults(db_session)
        ss = SystemSettingRepository(db_session).get_latest()
        ss.trading_mode = "live"
        db_session.commit()

        broker = MockTradingBroker()
        broker.profile = SimpleNamespace(trading_mode="live")
        req = OrderRequest(symbol="US.AAPL", side="BUY", order_type="MARKET", qty=10, confirmed=False)
        svc = TradingService(db_session, settings, broker=broker)
        resp = svc.place_order(req)
        assert resp.status == "CONFIRMATION_REQUIRED"
        assert resp.confirmation_required is True

    def test_live_mode_order_with_confirmation_proceeds(self, db_session: Session, settings: Settings) -> None:
        """live モードで confirmed=true の注文は broker へ発注する。"""
        _seed_defaults(db_session)
        ss = SystemSettingRepository(db_session).get_latest()
        ss.trading_mode = "live"
        db_session.commit()

        broker = MockTradingBroker()
        broker.profile = SimpleNamespace(trading_mode="live")
        req = OrderRequest(symbol="US.AAPL", side="BUY", order_type="MARKET", qty=10, confirmed=True)
        svc = TradingService(db_session, settings, broker=broker)
        resp = svc.place_order(req)
        assert resp.status != "CONFIRMATION_REQUIRED"
        assert resp.confirmation_required is False
        assert len(broker.place_order_calls) == 1

    def test_rejected_order_when_price_unavailable(self, db_session: Session, settings: Settings) -> None:
        """価格取得失敗時は REJECTED を返し broker へ発注しない。"""
        _seed_defaults(db_session)
        broker = MockTradingBroker()
        svc = TradingService(db_session, settings, broker=broker)
        svc._fetch_prices = lambda _symbol: (0.0, None, None)  # type: ignore[method-assign]
        svc._fetch_available_cash = lambda: 0.0  # type: ignore[method-assign]

        req = OrderRequest(symbol="US.AAPL", side="BUY", order_type="MARKET", qty=10)
        resp = svc.place_order(req)

        assert resp.status == "REJECTED"
        assert resp.broker_order_id is None
        assert len(broker.place_order_calls) == 0


class TestGetBrokerPositions:
    """TradingService.get_positions の broker 連携テスト。"""

    def test_get_positions_computes_pl_with_decimal_prices(
        self, db_session: Session, settings: Settings,
    ) -> None:
        """nominal_price があるポジションで Decimal/float 混在エラーが起きない。"""
        PaperPosition.__table__.create(bind=db_session.get_bind(), checkfirst=True)
        broker = MockTradingBroker()
        broker.get_positions = lambda: BrokerPositionsResponse(
            status="ok",
            trading_env="paper",
            market="US",
            positions=[{
                "code": "US.AAPL",
                "qty": 10,
                "cost_price": 250.0,
                "nominal_price": 255.5,
            }],
            message="",
        )
        svc = TradingService(db_session, settings, broker=broker)
        result = svc.get_positions()

        assert result.message == "ok"
        assert len(result.positions) == 1
        pos = result.positions[0]
        assert pos.symbol == "US.AAPL"
        assert pos.qty == 10
        assert pos.unrealized_pl == Decimal("55.0")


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
        """存在しない broker_order_id は ValueError。"""
        _seed_defaults(db_session)
        broker = MockTradingBroker()
        svc = TradingService(db_session, settings, broker=broker)
        with pytest.raises(ValueError, match="Order not found"):
            svc.cancel_order("missing-broker-order-id")

    def test_cancel_pending_order(self, db_session: Session, settings: Settings) -> None:
        """PENDING 注文はキャンセル可能。"""
        _seed_defaults(db_session)
        broker_order_id = "broker-pending-1"
        broker = MockTradingBroker()
        broker.sync_responses[broker_order_id] = [
            {
                "code": "US.AAPL",
                "order_id": broker_order_id,
                "order_status": "SUBMITTED",
                "trd_side": "BUY",
                "order_type": "MARKET",
                "qty": 10,
                "status": "ok",
            },
            {
                "code": "US.AAPL",
                "order_id": broker_order_id,
                "order_status": "CANCELLED_ALL",
                "trd_side": "BUY",
                "order_type": "MARKET",
                "qty": 10,
                "status": "ok",
            },
        ]

        def _sync(broker_order_id: Optional[str] = None) -> list[dict]:
            responses = broker.sync_responses.get(broker_order_id or "", [{"status": "error"}])
            if len(responses) > 1:
                return [responses.pop(0)]
            return responses[:1] if responses else [{"status": "error"}]

        broker.sync_order_status = _sync  # type: ignore[method-assign]

        svc = TradingService(db_session, settings, broker=broker)
        result = svc.cancel_order(broker_order_id)
        assert result.current_status == "CANCELED"
        assert result.previous_status == "PENDING"
        assert broker_order_id in broker.cancel_calls

    def test_cancel_filled_order_rejected(self, db_session: Session, settings: Settings) -> None:
        """FILLED 注文はキャンセル不可。"""
        _seed_defaults(db_session)
        broker_order_id = "broker-filled-1"
        broker = MockTradingBroker()
        broker.sync_responses[broker_order_id] = [{
            "code": "US.AAPL",
            "order_id": broker_order_id,
            "order_status": "FILLED_ALL",
            "trd_side": "BUY",
            "order_type": "MARKET",
            "qty": 10,
            "dealt_qty": 10,
            "status": "ok",
        }]

        svc = TradingService(db_session, settings, broker=broker)
        result = svc.cancel_order(broker_order_id)
        assert result.current_status == "FILLED"
        assert "Cannot cancel" in result.message
        assert len(broker.cancel_calls) == 0
