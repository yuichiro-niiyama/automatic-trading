"""PnlService のユニットテスト。"""

from datetime import date, datetime, timezone
from decimal import Decimal

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.config import Settings
from app.models.bot_setting import BotSetting
from app.models.order import Order
from app.models.paper_position import PaperPosition
from app.models.strategy_config import StrategyConfig
from app.models.system_setting import SystemSetting
from app.models.user import User
from app.models.watchlist_item import WatchlistItem
from app.models.strategy_set import StrategySet, StrategySetStrategy, StrategySetSymbol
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
    SystemSetting.__table__.create(bind=engine, checkfirst=True)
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
    db.add(BotSetting(enabled=False))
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

    def test_get_summary_counts_short_close_trades(self, db_session: Session, settings: Settings) -> None:
        """ショート決済（BUY）も勝敗集計に含まれる。"""
        _seed_bot_setting(db_session)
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
        svc._fetch_account_snapshot = lambda: (None, None, None)  # type: ignore[method-assign]
        svc._compute_unrealized_pl = lambda: Decimal("0")  # type: ignore[method-assign]
        summary = svc.get_summary(period="all")

        assert summary.total_trades == 2
        assert summary.total_wins == 1
        assert summary.win_rate == Decimal("0.5")
        assert summary.realized_pl == Decimal("0")

