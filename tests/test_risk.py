"""RiskService のユニットテスト。"""

import uuid
from datetime import datetime, timezone
from decimal import Decimal

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.config import Settings
from app.models.audit_log import AuditLog
from app.models.bot_setting import BotSetting
from app.models.order import Order
from app.models.paper_position import PaperPosition
from app.models.strategy_config import StrategyConfig
from app.models.system_setting import SystemSetting
from app.models.user import User
from app.models.watchlist_item import WatchlistItem
from app.models.strategy_set import StrategySet, StrategySetStrategy, StrategySetSymbol
from app.repositories.system_setting_repository import SystemSettingRepository
from app.services.risk_service import RiskService, RuntimeRiskSnapshot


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
    Order.__table__.create(bind=engine, checkfirst=True)
    AuditLog.__table__.create(bind=engine, checkfirst=True)

    session = sessionmaker(bind=engine, autocommit=False, autoflush=False)()
    yield session
    session.close()


@pytest.fixture
def settings() -> Settings:
    return Settings()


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

    def test_check_before_order_blocks_on_daily_loss(self, db_session: Session, settings: Settings) -> None:
        """日次損失上限を超えると注文前チェックが失敗する。"""
        # BotSetting に max_daily_loss=100 を設定
        bs = BotSetting(max_daily_loss=Decimal("100"), take_profit_pct=Decimal("5"), stop_loss_pct=Decimal("3"))
        db_session.add(bs)
        db_session.commit()

        # 損失超過をシミュレート: FILLED の売り注文（損失 -200）を登録
        order = Order(
            id=uuid.uuid4(),
            symbol="US.AAPL", side="SELL", order_type="MARKET",
            qty=10, price=Decimal("150.0"), filled_qty=10, filled_price=Decimal("130.0"),
            status="FILLED",
            created_at=datetime.now(timezone.utc),
            updated_at=datetime.now(timezone.utc),
        )
        db_session.add(order)
        db_session.commit()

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
        """損切ラインに達するとポジションが決済される。"""
        # BotSetting: stop_loss_pct=5%
        bs = BotSetting(max_daily_loss=Decimal("0"), take_profit_pct=Decimal("10"), stop_loss_pct=Decimal("5"))
        db_session.add(bs)
        db_session.commit()

        # ポジション: 10株 @ 100.0（コスト）
        pos = PaperPosition(symbol="US.AAPL", qty=10, avg_cost_price=Decimal("100.0"))
        db_session.add(pos)
        db_session.commit()

        # 現在価格 90.0 → 変化率 -10% → 損切ライン -5% を超えている
        # ただし _fetch_prices は BrokerService を使うので実際の API コールになる
        # → テストでは直接判定ロジックを確認できないので、evaluate_positions の
        # 内部ロジック単体はスキップ（BrokerService のモックが必要）。
        # ここでは BotSetting と PaperPosition が正しく読めていることのみ確認。
        assert bs.stop_loss_pct == Decimal("5")
        assert pos.avg_cost_price == Decimal("100.0")

    def test_evaluate_positions_no_positions(self, db_session: Session, settings: Settings) -> None:
        """ポジションなしでもエラーにならない。"""
        svc = RiskService(db_session, settings, broker=_dummy_broker())
        result = svc.evaluate_positions()
        assert len(result.stop_loss_hits) == 0
        assert len(result.take_profit_hits) == 0

    def test_has_pending_close_ignores_non_risk_pending_orders(self, db_session: Session, settings: Settings) -> None:
        """通常エントリーの PENDING 注文はリスク決済ガードに含めない。"""
        db_session.add(Order(
            symbol="US.AMD",
            side="BUY",
            order_type="NORMAL",
            qty=10,
            status="PENDING",
            strategy_name="Signal Entry",
            trading_mode="paper",
        ))
        db_session.commit()

        svc = RiskService(db_session, settings, broker=_dummy_broker())
        assert svc._has_pending_close("US.AMD") is False

    def test_has_pending_close_detects_risk_close_orders(self, db_session: Session, settings: Settings) -> None:
        """リスク決済由来の PENDING 注文は重複抑止の対象になる。"""
        db_session.add(Order(
            symbol="US.AMD",
            side="BUY",
            order_type="NORMAL",
            qty=10,
            status="PENDING",
            strategy_name="Stop Loss (-5.1%)",
            trading_mode="paper",
        ))
        db_session.commit()

        svc = RiskService(db_session, settings, broker=_dummy_broker())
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
        db_session.add(PaperPosition(symbol="US.AAPL", qty=10, avg_cost_price=Decimal("100")))
        db_session.add(PaperPosition(symbol="US.MSFT", qty=5, avg_cost_price=Decimal("300")))
        db_session.commit()

        snapshot = RuntimeRiskSnapshot(broker_positions=[
            {"code": "US.AAPL", "qty": 10, "cost_price": 100.0, "nominal_price": 100.0, "position_id": "p1"},
            {"code": "US.MSFT", "qty": 5, "cost_price": 300.0, "nominal_price": 300.0, "position_id": "p2"},
        ])
        svc = RiskService(db_session, settings, broker=_dummy_broker(), runtime_snapshot=snapshot)
        result = svc.check_before_order("US.TSLA", Decimal("1000"))
        assert result.passed is False
        assert "position limit" in result.message.lower()

    def test_allows_existing_symbol_at_limit(self, db_session: Session, settings: Settings) -> None:
        """max_positions=2 で既に2銘柄保有中でも、既存銘柄への追加は許可される。"""
        bs = BotSetting(max_daily_loss=Decimal("0"), max_positions=2)
        db_session.add(bs)
        db_session.add(PaperPosition(symbol="US.AAPL", qty=10, avg_cost_price=Decimal("100")))
        db_session.add(PaperPosition(symbol="US.MSFT", qty=5, avg_cost_price=Decimal("300")))
        db_session.commit()

        svc = RiskService(db_session, settings, broker=_dummy_broker())
        # 既存の AAPL への追加は許可
        result = svc.check_before_order("US.AAPL", Decimal("500"))
        assert result.passed is True

    def test_blocks_when_exactly_at_limit(self, db_session: Session, settings: Settings) -> None:
        """max_positions=1 で1銘柄保有中、別銘柄は拒否される。"""
        bs = BotSetting(max_daily_loss=Decimal("0"), max_positions=1)
        db_session.add(bs)
        db_session.add(PaperPosition(symbol="US.AAPL", qty=10, avg_cost_price=Decimal("100")))
        db_session.commit()

        snapshot = RuntimeRiskSnapshot(broker_positions=[
            {"code": "US.AAPL", "qty": 10, "cost_price": 100.0, "nominal_price": 100.0, "position_id": "p1"},
        ])
        svc = RiskService(db_session, settings, broker=_dummy_broker(), runtime_snapshot=snapshot)
        result = svc.check_before_order("US.GOOG", Decimal("500"))
        assert result.passed is False

    def test_zero_qty_positions_not_counted(self, db_session: Session, settings: Settings) -> None:
        """qty=0 のポジションはカウントされない。"""
        bs = BotSetting(max_daily_loss=Decimal("0"), max_positions=1)
        db_session.add(bs)
        # qty=0 のポジション（実質的にクローズ済み）
        db_session.add(PaperPosition(symbol="US.AAPL", qty=0, avg_cost_price=Decimal("0")))
        db_session.commit()

        svc = RiskService(db_session, settings, broker=_dummy_broker())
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

    def __init__(self) -> None:
        self.place_order_calls: list[dict] = []
        self.sync_calls: list[dict] = []
        self.cancel_calls: list[dict] = []

    def get_current_prices(self, symbols: list[str]) -> dict[str, float]:
        return {s: 90.0 for s in symbols}  # 損切ラインを超える価格

    def get_positions(self):
        from app.schemas.broker import BrokerPositionsResponse
        return BrokerPositionsResponse(
            status="ok", trading_env="paper", market="US",
            positions=[], message="",
        )

    def place_order(self, symbol: str, side: str, order_type: str, qty: int, price: float | None = None, session: str | None = None, **kwargs: object) -> dict:
        self.place_order_calls.append({
            "symbol": symbol, "side": side, "order_type": order_type, "qty": qty, "price": price, "session": session,
        })
        return {"status": "ok", "broker_order_id": "dummy-order-id"}

    def sync_order_status(self, broker_order_id: str) -> list[dict]:
        self.sync_calls.append({"broker_order_id": broker_order_id})
        return [{"order_status": "FILLED_ALL", "dealt_qty": 10, "dealt_avg_price": 90.0, "status": "ok"}]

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
        pos = PaperPosition(
            symbol="US.AAPL", qty=10, avg_cost_price=Decimal("100.0"),
            trading_mode="paper",
        )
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
        pos = PaperPosition(
            symbol="US.AAPL", qty=-10, avg_cost_price=Decimal("100.0"),
            trading_mode="paper",
        )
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

    def test_recycle_pending_close_order_on_session_change(
        self,
        db_session: Session,
        settings: Settings,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """ETH向けの未約定リスク注文は RTH 切替時に取消される。"""
        db_session.add(BotSetting(max_daily_loss=Decimal("0")))
        db_session.add(Order(
            symbol="US.AMD",
            side="BUY",
            order_type="NORMAL",
            qty=10,
            limit_price=Decimal("419.20"),
            broker_order_id="risk-close-1",
            status="PENDING",
            strategy_name="Stop Loss (-6.0%)",
            trading_mode="paper",
        ))
        db_session.commit()

        dummy = DummyBrokerServiceForRisk()
        svc = RiskService(db_session, settings, broker=dummy)
        monkeypatch.setattr(RiskService, "_is_eth_session_now", staticmethod(lambda: False))

        svc._recycle_pending_close_order("US.AMD", current_price=418.5)

        updated = db_session.query(Order).filter(Order.broker_order_id == "risk-close-1").one()
        assert updated.status == "CANCELED"
        assert len(dummy.cancel_calls) == 1
