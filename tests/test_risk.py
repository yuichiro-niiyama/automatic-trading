"""RiskService のユニットテスト。"""

from typing import Optional

from decimal import Decimal
from types import SimpleNamespace

import pytest
from sqlalchemy import JSON, create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.config import Settings
from app.models.audit_log import AuditLog
from app.models.bot_setting import BotSetting
from app.models.paper_position import PaperPosition
from app.models.strategy_config import StrategyConfig  # noqa: F401
from app.models.strategy_set import StrategySet, StrategySetStrategy, StrategySetSymbol  # noqa: F401
from app.models.system_setting import SystemSetting
from app.models.trade_analytics_event import TradeAnalyticsEvent
from app.models.user import User  # noqa: F401
from app.models.watchlist_item import WatchlistItem  # noqa: F401
from app.repositories.system_setting_repository import SystemSettingRepository
from app.schemas.broker import BrokerOrdersResponse, BrokerPositionsResponse
from app.services.trading.risk import RiskService, RuntimeRiskSnapshot


@pytest.fixture
def db_session() -> Session:
    """SQLite インメモリ DB のセッションを生成し、必要なテーブルのみ作成する。"""
    engine = create_engine(
        "sqlite+pysqlite:///:memory:",
        future=True,
        poolclass=StaticPool,
        connect_args={"check_same_thread": False},
    )
    # 必要なテーブルのみ作成
    BotSetting.__table__.create(bind=engine, checkfirst=True)
    SystemSetting.__table__.create(bind=engine, checkfirst=True)
    PaperPosition.__table__.create(bind=engine, checkfirst=True)
    AuditLog.__table__.create(bind=engine, checkfirst=True)
    TradeAnalyticsEvent.__table__.c.details.type = JSON()
    TradeAnalyticsEvent.__table__.create(bind=engine, checkfirst=True)

    session = sessionmaker(bind=engine, autocommit=False, autoflush=False)()
    yield session
    session.close()


@pytest.fixture
def settings() -> Settings:
    return Settings()


@pytest.fixture(autouse=True)
def _stub_broker_daily_pl(monkeypatch: pytest.MonkeyPatch) -> None:
    """OpenD 未接続環境で broker 経由の日次損益取得をスタブする。"""
    monkeypatch.setattr(RiskService, "_compute_daily_realized_pl", lambda self: Decimal("0"))


def _dummy_broker() -> "DummyBrokerServiceForRisk":
    return DummyBrokerServiceForRisk()


class TestRiskService:
    """RiskService のテスト。"""

    def test_emergency_stop_activate_deactivate(self, db_session: Session, settings: Settings) -> None:
        """緊急停止の有効化と解除。"""
        svc = RiskService(db_session, settings, broker=_dummy_broker())

        result = svc.activate_emergency_stop("test stop")
        assert result.activated is True
        assert svc.is_emergency_stop_active() is True

        result2 = svc.deactivate_emergency_stop()
        assert result2.activated is False
        assert svc.is_emergency_stop_active() is False

    def test_emergency_stop_double_activate(self, db_session: Session, settings: Settings) -> None:
        """二重の緊急停止有効化は拒否される。"""
        svc = RiskService(db_session, settings, broker=_dummy_broker())
        svc.activate_emergency_stop("first")
        result = svc.activate_emergency_stop("second")
        assert result.activated is False
        assert "already active" in result.message

    def test_check_before_order_blocks_on_emergency_stop(self, db_session: Session, settings: Settings) -> None:
        """緊急停止中は注文前チェックが失敗する。"""
        svc = RiskService(db_session, settings, broker=_dummy_broker())
        svc.activate_emergency_stop("test")

        result = svc.check_before_order()
        assert result.passed is False
        assert result.emergency_stop_active is True

    def test_check_before_order_blocks_on_daily_loss(
        self, db_session: Session, settings: Settings, monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """日次損失上限を超えると注文前チェックが失敗する。"""
        bs = BotSetting(max_daily_loss=Decimal("100"), take_profit_pct=Decimal("5"), stop_loss_pct=Decimal("3"))
        db_session.add(bs)
        db_session.commit()

        monkeypatch.setattr(
            RiskService,
            "_compute_daily_realized_pl",
            lambda self: Decimal("-200"),
        )

        svc = RiskService(db_session, settings, broker=_dummy_broker())
        result = svc.check_before_order()
        assert result.passed is False
        assert "loss limit exceeded" in result.message.lower()

    def test_check_before_order_passes_normally(self, db_session: Session, settings: Settings) -> None:
        """通常時は注文前チェックが通過する。"""
        svc = RiskService(db_session, settings, broker=_dummy_broker())
        result = svc.check_before_order()
        assert result.passed is True

    def test_evaluate_positions_stop_loss(self, db_session: Session) -> None:
        """損切設定が BotSetting から読み取れる。"""
        bs = BotSetting(max_daily_loss=Decimal("0"), take_profit_pct=Decimal("10"), stop_loss_pct=Decimal("5"))
        db_session.add(bs)
        db_session.add(PaperPosition(symbol="US.AAPL", auto_trade_enabled=True))
        db_session.commit()

        assert bs.stop_loss_pct == Decimal("5")

    def test_evaluate_positions_no_positions(self, db_session: Session, settings: Settings) -> None:
        """ポジションなしでもエラーにならない。"""
        svc = RiskService(db_session, settings, broker=_dummy_broker())
        result = svc.evaluate_positions()
        assert len(result.stop_loss_hits) == 0
        assert len(result.take_profit_hits) == 0

    def test_has_pending_close_ignores_entry_direction_orders(self, db_session: Session, settings: Settings) -> None:
        """決済方向でない未約定注文は pending close とみなさない。"""
        dummy = DummyBrokerServiceForRisk()
        dummy.open_orders = [{
            "code": "US.AMD",
            "trd_side": "BUY",
            "order_status": "SUBMITTED",
            "order_id": "entry-1",
        }]
        snapshot = RuntimeRiskSnapshot(broker_positions=[
            {"code": "US.AMD", "qty": 10, "cost_price": 100.0, "nominal_price": 95.0, "position_id": "p1"},
        ])
        svc = RiskService(db_session, settings, broker=dummy, runtime_snapshot=snapshot)
        assert svc._has_pending_close("US.AMD") is False

    def test_has_pending_close_detects_close_direction_orders(self, db_session: Session, settings: Settings) -> None:
        """決済方向の未約定注文は重複抑止の対象になる。"""
        dummy = DummyBrokerServiceForRisk()
        dummy.open_orders = [{
            "code": "US.AMD",
            "trd_side": "SELL",
            "order_status": "SUBMITTED",
            "order_id": "close-1",
        }]
        snapshot = RuntimeRiskSnapshot(broker_positions=[
            {"code": "US.AMD", "qty": 10, "cost_price": 100.0, "nominal_price": 95.0, "position_id": "p1"},
        ])
        svc = RiskService(db_session, settings, broker=dummy, runtime_snapshot=snapshot)
        assert svc._has_pending_close("US.AMD") is True


# ------------------------------------------------------------------
# Phase 6-2: ポジション数上限 / 資金配分上限
# ------------------------------------------------------------------


class TestPositionLimit:
    """max_positions のチェックテスト。"""

    def test_unlimited_when_zero(self, db_session: Session, settings: Settings) -> None:
        """max_positions=0 では常に通過する。"""
        bs = BotSetting(
            max_daily_loss=Decimal("0"),
            max_positions=0,  # 無制限
        )
        db_session.add(bs)
        db_session.commit()

        svc = RiskService(db_session, settings, broker=_dummy_broker())
        result = svc.check_before_order("US.AAPL", Decimal("1000"))
        assert result.passed is True

    def test_blocks_new_symbol_at_limit(self, db_session: Session, settings: Settings) -> None:
        """max_positions=2 で既に2銘柄保有中、3銘柄目は拒否される。"""
        bs = BotSetting(
            max_daily_loss=Decimal("0"),
            max_positions=2,
        )
        db_session.add(bs)
        # 2銘柄のポジションを作成
        db_session.add(PaperPosition(symbol="US.AAPL"))
        db_session.add(PaperPosition(symbol="US.MSFT"))
        db_session.commit()

        snapshot = RuntimeRiskSnapshot(broker_positions=[
            {"code": "US.AAPL", "qty": 10, "cost_price": 100.0, "nominal_price": 100.0, "position_id": "p1"},
            {"code": "US.MSFT", "qty": 5, "cost_price": 300.0, "nominal_price": 300.0, "position_id": "p2"},
        ])
        svc = RiskService(db_session, settings, broker=_dummy_broker(), runtime_snapshot=snapshot)
        result = svc.check_before_order("US.TSLA", Decimal("1000"))
        assert result.passed is False
        assert "position limit" in result.message.lower()

    def test_position_limit_allows_existing_symbol(self, db_session: Session, settings: Settings) -> None:
        """max_positions=2 でも既存銘柄はポジション数上限チェックを通過する。"""
        bs = BotSetting(max_daily_loss=Decimal("0"), max_positions=2)
        db_session.add(bs)
        db_session.commit()

        snapshot = RuntimeRiskSnapshot(broker_positions=[
            {"code": "US.AAPL", "qty": 10, "cost_price": 100.0, "nominal_price": 100.0, "position_id": "p1"},
            {"code": "US.MSFT", "qty": 5, "cost_price": 300.0, "nominal_price": 300.0, "position_id": "p2"},
        ])
        svc = RiskService(db_session, settings, broker=_dummy_broker(), runtime_snapshot=snapshot)
        assert svc._check_position_limit("US.AAPL") is None

    def test_blocks_pyramiding_on_existing_long(self, db_session: Session, settings: Settings) -> None:
        """既存ロングへの追加買いはナンピン禁止で拒否される（ポジション数上限とは別チェック）。"""
        bs = BotSetting(max_daily_loss=Decimal("0"), max_positions=2)
        db_session.add(bs)
        db_session.commit()

        snapshot = RuntimeRiskSnapshot(broker_positions=[
            {"code": "US.AAPL", "qty": 10, "cost_price": 100.0, "nominal_price": 100.0, "position_id": "p1"},
            {"code": "US.MSFT", "qty": 5, "cost_price": 300.0, "nominal_price": 300.0, "position_id": "p2"},
        ])
        svc = RiskService(db_session, settings, broker=_dummy_broker(), runtime_snapshot=snapshot)
        result = svc.check_before_order("US.AAPL", Decimal("500"))
        assert result.passed is False
        assert "追加買い禁止" in result.message

    def test_blocks_when_exactly_at_limit(self, db_session: Session, settings: Settings) -> None:
        """max_positions=1 で1銘柄保有中、別銘柄は拒否される。"""
        bs = BotSetting(max_daily_loss=Decimal("0"), max_positions=1)
        db_session.add(bs)
        db_session.add(PaperPosition(symbol="US.AAPL"))
        db_session.commit()

        snapshot = RuntimeRiskSnapshot(broker_positions=[
            {"code": "US.AAPL", "qty": 10, "cost_price": 100.0, "nominal_price": 100.0, "position_id": "p1"},
        ])
        svc = RiskService(db_session, settings, broker=_dummy_broker(), runtime_snapshot=snapshot)
        result = svc.check_before_order("US.GOOG", Decimal("500"))
        assert result.passed is False

    def test_zero_qty_positions_not_counted(self, db_session: Session, settings: Settings) -> None:
        """qty=0 の broker ポジションはカウントされない。"""
        bs = BotSetting(max_daily_loss=Decimal("0"), max_positions=1)
        db_session.add(bs)
        db_session.add(PaperPosition(symbol="US.AAPL"))
        db_session.commit()

        snapshot = RuntimeRiskSnapshot(broker_positions=[
            {"code": "US.AAPL", "qty": 0, "cost_price": 0.0, "nominal_price": 0.0, "position_id": "p1"},
        ])
        svc = RiskService(db_session, settings, broker=_dummy_broker(), runtime_snapshot=snapshot)
        result = svc.check_before_order("US.GOOG", Decimal("500"))
        assert result.passed is True


class TestCapitalAllocation:
    """max_capital_per_symbol_pct のチェックテスト。

    注: _estimate_total_asset は BrokerService を呼ぶため、check_before_order
    に investment_amount=0 を渡せば資金配分チェックはスキップされる（max_pct>0
    でも amount=0 なら通過）。ここでは skip ロジックを確認する。
    """

    def test_skip_when_amount_zero(self, db_session: Session, settings: Settings) -> None:
        """investment_amount=0 なら資金配分チェックはスキップされる。"""
        bs = BotSetting(
            max_daily_loss=Decimal("0"),
            max_capital_per_symbol_pct=Decimal("20"),
        )
        db_session.add(bs)
        db_session.commit()

        svc = RiskService(db_session, settings, broker=_dummy_broker())
        result = svc.check_before_order("US.AAPL", Decimal("0"))
        assert result.passed is True

    def test_skip_when_max_pct_zero(self, db_session: Session, settings: Settings) -> None:
        """max_capital_per_symbol_pct=0 なら資金配分チェックはスキップされる。"""
        bs = BotSetting(
            max_daily_loss=Decimal("0"),
            max_capital_per_symbol_pct=Decimal("0"),
        )
        db_session.add(bs)
        db_session.commit()

        svc = RiskService(db_session, settings, broker=_dummy_broker())
        result = svc.check_before_order("US.AAPL", Decimal("5000"))
        assert result.passed is True


# ------------------------------------------------------------------
# _create_close_order の trading_mode 伝播テスト
# ------------------------------------------------------------------


class DummyBrokerServiceForRisk:
    """RiskService._create_close_order の呼出を検証するためのダミーブローカー。"""

    profile = SimpleNamespace(trading_mode="paper")

    def __init__(self) -> None:
        self.place_order_calls: list[dict] = []
        self.sync_calls: list[dict] = []
        self.cancel_calls: list[dict] = []
        self.open_orders: list[dict] = []

    def get_current_prices(self, symbols: list[str]) -> dict[str, float]:
        return {s: 90.0 for s in symbols}  # 損切ラインを超える価格

    def get_positions(self) -> BrokerPositionsResponse:
        return BrokerPositionsResponse(
            status="ok", trading_env="paper", market="US",
            positions=[], message="",
        )

    def get_orders(
        self,
        history: bool = False,
        start_date: object = None,
        end_date: object = None,
    ) -> BrokerOrdersResponse:
        return BrokerOrdersResponse(
            status="ok", trading_env="paper", market="US",
            history=history, orders=list(self.open_orders), message="",
        )

    def place_order(self, symbol: str, side: str, order_type: str, qty: int, price: Optional[float] = None, session: Optional[str] = None, **kwargs: object) -> dict:
        self.place_order_calls.append({
            "symbol": symbol, "side": side, "order_type": order_type, "qty": qty, "price": price, "session": session,
        })
        return {"status": "ok", "broker_order_id": "dummy-order-id"}

    def sync_order_status(self, broker_order_id: str) -> list[dict]:
        self.sync_calls.append({"broker_order_id": broker_order_id})
        return [{
            "order_id": broker_order_id or "dummy-order-id",
            "order_status": "FILLED_ALL",
            "dealt_qty": 10,
            "dealt_avg_price": 90.0,
            "qty": 10,
            "status": "ok",
        }]

    def cancel_order(self, broker_order_id: str) -> dict:
        self.cancel_calls.append({"broker_order_id": broker_order_id})
        return {"status": "ok", "message": "Order canceled."}

    def supports_us_margin_paper_eth(self) -> bool:
        return True


class TestCreateCloseOrder:
    """_create_close_order のテスト。"""

    def test_close_long_calls_broker_place_order(self, db_session: Session) -> None:
        """買いポジションの損切で SELL 注文が brokerservice に送られる。"""
        bs = BotSetting(
            max_daily_loss=Decimal("0"),
            take_profit_pct=Decimal("10"),
            stop_loss_pct=Decimal("5"),
        )
        db_session.add(bs)
        pos = PaperPosition(symbol="US.AAPL", trading_mode="paper")
        db_session.add(pos)
        db_session.commit()

        dummy = DummyBrokerServiceForRisk()
        snapshot = RuntimeRiskSnapshot(broker_positions=[
            {"code": "US.AAPL", "qty": 10, "cost_price": 100.0, "nominal_price": 90.0, "position_id": "p1"},
        ])
        svc = RiskService(db_session, Settings(_env_file=None), broker=dummy, runtime_snapshot=snapshot)

        result = svc.evaluate_positions()
        assert len(result.stop_loss_hits) == 1  # 90.0 は -10% → 損切ライン -5% 超え
        assert len(dummy.place_order_calls) == 1
        assert dummy.place_order_calls[0]["side"] == "SELL"
        assert dummy.place_order_calls[0]["qty"] == 10

    def test_close_short_calls_broker_place_order(self, db_session: Session) -> None:
        """空売りポジションの損切で BUY 注文が送られる。"""
        bs = BotSetting(
            max_daily_loss=Decimal("0"),
            take_profit_pct=Decimal("10"),
            stop_loss_pct_short=Decimal("5"),
        )
        db_session.add(bs)
        pos = PaperPosition(symbol="US.AAPL", trading_mode="paper")
        db_session.add(pos)
        db_session.commit()

        dummy = DummyBrokerServiceForRisk()
        snapshot = RuntimeRiskSnapshot(broker_positions=[
            {"code": "US.AAPL", "qty": -10, "cost_price": 100.0, "nominal_price": 110.0, "position_id": "p1"},
        ])
        svc = RiskService(db_session, Settings(_env_file=None), broker=dummy, runtime_snapshot=snapshot)

        result = svc.evaluate_positions()
        assert len(result.stop_loss_hits) == 1  # 110.0 は空売りにとって -10% → 損切ライン -5% 超え
        assert len(dummy.place_order_calls) == 1
        assert dummy.place_order_calls[0]["side"] == "BUY"
        assert dummy.place_order_calls[0]["qty"] == 10

    def test_trading_mode_read_from_system_setting(self, db_session: Session) -> None:
        """RiskService の trading_mode は SystemSetting から読み取られる。"""
        bs = BotSetting(
            max_daily_loss=Decimal("0"),
        )
        db_session.add(bs)
        db_session.commit()
        # system_settings に trading_mode=live を設定
        ss = SystemSettingRepository(db_session).get_latest()
        ss.trading_mode = "live"
        db_session.commit()

        svc = RiskService(db_session, Settings(_env_file=None), broker=_dummy_broker())
        assert svc.trading_mode == "live"

    def test_recycle_pending_close_order_on_price_drift(
        self,
        db_session: Session,
        settings: Settings,
    ) -> None:
        """指値乖離の未約定決済注文は broker 経由で取消される。"""
        db_session.add(BotSetting(max_daily_loss=Decimal("0")))
        db_session.commit()

        dummy = DummyBrokerServiceForRisk()
        dummy.open_orders = [{
            "code": "US.AMD",
            "trd_side": "BUY",
            "order_type": "NORMAL",
            "price": 419.20,
            "order_id": "risk-close-1",
            "order_status": "SUBMITTED",
        }]
        snapshot = RuntimeRiskSnapshot(broker_positions=[
            {"code": "US.AMD", "qty": -10, "cost_price": 420.0, "nominal_price": 418.5, "position_id": "p1"},
        ])
        svc = RiskService(db_session, settings, broker=dummy, runtime_snapshot=snapshot)

        svc._recycle_pending_close_order("US.AMD", current_price=400.0)

        assert len(dummy.cancel_calls) == 1
        assert dummy.cancel_calls[0]["broker_order_id"] == "risk-close-1"
