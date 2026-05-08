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
        """再集計で実現損益と勝敗件数が更新され、過去日の評価損益は 0 に統一される。

        moomoo は過去日の評価損益スナップショットを提供しないため、
        rebuild は moomoo 履歴注文を信頼源として実現損益のみ正しく再計算し、
        unrealized_pl は 0、total_pl=realized_pl に統一する仕様。
        """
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
        db_session.commit()

        svc = PnlService(db_session, settings)
        # broker 依存テストを避けるため、moomoo 履歴の代わりに固定の closed_trades を返す。
        svc._collect_closed_trades_from_broker_orders = (  # type: ignore[method-assign]
            lambda start_date=None, end_date=None: [
                {
                    "date": date(2026, 5, 8),
                    "symbol": "US.AAPL",
                    "realized_pl": Decimal("20"),
                    "strategy_name": "unknown",
                }
            ]
        )

        # rebuild_history は内部で _build_daily_realized_from_broker_orders を使うが、
        # このメソッドは broker.orders ベースなので、broker 自体をモックする。
        from app.schemas.broker import BrokerOrdersResponse

        class _DummyBroker:
            def get_orders(self, history: bool = False) -> BrokerOrdersResponse:
                return BrokerOrdersResponse(
                    status="ok",
                    trading_env="SIMULATE",
                    market="US",
                    history=True,
                    orders=[
                        {
                            "code": "US.AAPL",
                            "trd_side": "SELL",
                            "qty": 2,
                            "dealt_qty": 2,
                            "dealt_avg_price": 110,
                            "create_time": "2026-05-08 12:00:00",
                            "updated_time": "2026-05-08 12:00:00",
                            "order_status": "FILLED_ALL",
                            "order_id": "X1",
                        },
                        {
                            "code": "US.AAPL",
                            "trd_side": "BUY",
                            "qty": 2,
                            "dealt_qty": 2,
                            "dealt_avg_price": 100,
                            "create_time": "2026-05-08 11:00:00",
                            "updated_time": "2026-05-08 11:00:00",
                            "order_status": "FILLED_ALL",
                            "order_id": "X2",
                        },
                    ],
                    message="ok",
                )

        import app.services.pnl_service as pnl_module

        original_broker = pnl_module.BrokerService
        pnl_module.BrokerService = lambda *args, **kwargs: _DummyBroker()  # type: ignore[assignment]
        try:
            result = svc.rebuild_history(days=30)
        finally:
            pnl_module.BrokerService = original_broker

        updated = db_session.query(DailyPnl).filter(DailyPnl.date == date(2026, 5, 8)).first()

        assert result.updated_days >= 1
        assert updated is not None
        assert updated.realized_pl == Decimal("20")
        assert updated.total_trades == 1
        assert updated.winning_trades == 1
        # 新仕様：過去日の評価損益は 0 に統一、total_pl = realized_pl。
        assert updated.unrealized_pl == Decimal("0")
        assert updated.total_pl == Decimal("20")

    def test_get_summary_counts_short_close_trades(self, db_session: Session, settings: Settings) -> None:
        """ショート決済（BUY）も勝敗集計に含まれる。"""
        _seed_bot_setting(db_session)
        db_session.add(DailyPnl(
            date=date(2026, 5, 8),
            trading_mode="paper",
            realized_pl=Decimal("0"),
            unrealized_pl=Decimal("0"),
            total_pl=Decimal("0"),
            total_trades=0,
            winning_trades=0,
        ))
        db_session.add_all([
            Order(
                symbol="US.AMD",
                side="SELL",
                order_type="MARKET",
                qty=10,
                filled_qty=10,
                filled_price=Decimal("100"),
                status="FILLED",
                strategy_name="Signal Entry",
                trading_mode="paper",
                updated_at=datetime(2026, 5, 8, 10, 0, 0, tzinfo=timezone.utc),
            ),
            Order(
                symbol="US.AMD",
                side="BUY",
                order_type="MARKET",
                qty=10,
                filled_qty=10,
                filled_price=Decimal("90"),
                status="FILLED",
                strategy_name="Stop Loss (-5.0%)",
                trading_mode="paper",
                updated_at=datetime(2026, 5, 8, 10, 5, 0, tzinfo=timezone.utc),
            ),
            Order(
                symbol="US.AMD",
                side="SELL",
                order_type="MARKET",
                qty=10,
                filled_qty=10,
                filled_price=Decimal("100"),
                status="FILLED",
                strategy_name="Signal Entry",
                trading_mode="paper",
                updated_at=datetime(2026, 5, 8, 10, 10, 0, tzinfo=timezone.utc),
            ),
            Order(
                symbol="US.AMD",
                side="BUY",
                order_type="MARKET",
                qty=10,
                filled_qty=10,
                filled_price=Decimal("110"),
                status="FILLED",
                strategy_name="Stop Loss (-5.0%)",
                trading_mode="paper",
                updated_at=datetime(2026, 5, 8, 10, 15, 0, tzinfo=timezone.utc),
            ),
        ])
        db_session.commit()

        svc = PnlService(db_session, settings)
        svc._collect_closed_trades_from_broker_orders = lambda start_date=None: [  # type: ignore[method-assign]
            {"symbol": "US.AMD", "strategy_name": "unknown", "realized_pl": Decimal("100")},
            {"symbol": "US.AMD", "strategy_name": "unknown", "realized_pl": Decimal("-100")},
        ]
        summary = svc.get_summary(period="all")

        assert summary.total_trades == 2
        assert summary.total_wins == 1
        assert summary.win_rate == Decimal("0.5")
        assert summary.realized_pl == Decimal("0")

    def test_compute_today_reads_prev_assets_without_persist(self, db_session: Session, settings: Settings) -> None:
        """persist=False でも前日資産を参照して前日比を返す。"""
        _seed_bot_setting(db_session)
        db_session.add(DailyPnl(
            date=date(2026, 5, 7),
            trading_mode="paper",
            realized_pl=Decimal("0"),
            unrealized_pl=Decimal("0"),
            total_pl=Decimal("0"),
            total_assets=Decimal("1000"),
            total_trades=0,
            winning_trades=0,
        ))
        db_session.commit()

        svc = PnlService(db_session, settings)
        svc._market_today = lambda: date(2026, 5, 8)  # type: ignore[method-assign]
        svc._fetch_account_snapshot = lambda: (Decimal("1100"), Decimal("100"), Decimal("0"))  # type: ignore[method-assign]
        svc._compute_today_total_from_positions = lambda: (Decimal("50"), Decimal("10"))  # type: ignore[method-assign]
        svc._collect_closed_trades_from_broker_orders = lambda start_date=None, end_date=None: []  # type: ignore[method-assign]

        res = svc.compute_today(persist=False)
        assert res.prev_day_assets == Decimal("1000")
        assert res.day_change == Decimal("100")
