"""TradingLoop のユニットテスト。

非同期のライフサイクルテストは asyncio.run() で直接実行し、
DB に依存するスキップ条件のテストは SQLite で必要なテーブルのみ作成して検証する。
StrategyConfig は JSONB カラムを含むため SQLite ではテーブル作成不可。
そのため strategy 不在時のスキップはテスト対象外とする。
"""

from typing import Optional

import asyncio
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.config import Settings
from app.models.bot_setting import BotSetting
from app.models.paper_position import PaperPosition
from app.models.strategy_config import StrategyConfig
from app.models.system_setting import SystemSetting
from app.models.user import User
from app.models.watchlist_item import WatchlistItem
from app.models.strategy_set import StrategySet, StrategySetStrategy, StrategySetSymbol
from app.services.trading_loop import TradingLoop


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
    WatchlistItem.__table__.create(bind=engine, checkfirst=True)

    session = sessionmaker(bind=engine, autocommit=False, autoflush=False)()
    yield session
    session.close()


@pytest.fixture
def settings() -> Settings:
    return Settings()


def _seed_bot_settings(db: Session, **kwargs: object) -> BotSetting:
    bs = BotSetting(
        max_daily_loss=kwargs.get("max_daily_loss", 1000),  # type: ignore[arg-type]
        take_profit_pct=kwargs.get("take_profit_pct", 10),  # type: ignore[arg-type]
        stop_loss_pct=kwargs.get("stop_loss_pct", 5),  # type: ignore[arg-type]
        enabled=bool(kwargs.get("enabled", False)),
        emergency_stop_active=bool(kwargs.get("emergency_stop_active", False)),
        emergency_stop_reason=str(kwargs.get("emergency_stop_reason", "")) or None,
    )
    db.add(bs)
    db.commit()
    db.refresh(bs)
    return bs


def _seed_watchlist(db: Session, symbols: Optional[list[str]] = None) -> None:
    for sym in (symbols or ["US.AAPL"]):
        db.add(WatchlistItem(symbol=sym, name=sym, market="US"))
    db.commit()


class TestTradingLoopLifecycle:
    """TradingLoop の起動・停止ライフサイクルのテスト。"""

    def test_start_sets_is_running(self, settings: Settings) -> None:
        """start() 後は is_running が True になる。"""
        async def _test() -> None:
            loop = TradingLoop(settings)
            assert loop.is_running is False
            await loop.start()
            assert loop.is_running is True
            await loop.stop()

        asyncio.run(_test())

    def test_stop_clears_is_running(self, settings: Settings) -> None:
        """stop() 後は is_running が False になる。"""
        async def _test() -> None:
            loop = TradingLoop(settings)
            await loop.start()
            assert loop.is_running is True
            await loop.stop()
            assert loop.is_running is False

        asyncio.run(_test())

    def test_double_start_is_noop(self, settings: Settings) -> None:
        """二重 start は何もしない。"""
        async def _test() -> None:
            loop = TradingLoop(settings)
            await loop.start()
            await loop.start()
            assert loop.is_running is True
            await loop.stop()

        asyncio.run(_test())

    def test_double_stop_is_noop(self, settings: Settings) -> None:
        """二重 stop は何もしない。"""
        async def _test() -> None:
            loop = TradingLoop(settings)
            await loop.start()
            await loop.stop()
            await loop.stop()
            assert loop.is_running is False

        asyncio.run(_test())


class TestTradingLoopSkipConditions:
    """取引ループのスキップ条件のテスト。"""

    def test_skip_when_bot_disabled(self, db_session: Session, settings: Settings) -> None:
        """bot_enabled=false の場合は即座に return する。"""
        _seed_bot_settings(db_session, enabled=False)
        # 他のテーブルは不要（bot_enabled チェックで最初に return するため）
        loop = TradingLoop(settings)
        loop._execute_cycle(db_session)

    def test_skip_when_emergency_stop_active(self, db_session: Session, settings: Settings) -> None:
        """緊急停止中は即座に return する。"""
        _seed_bot_settings(db_session, enabled=True)
        _seed_bot_settings(db_session, emergency_stop_active=True, emergency_stop_reason="test")
        # watchlist/strategy は不要（emergency_stop チェックで return するため）
        loop = TradingLoop(settings)
        loop._execute_cycle(db_session)

    def test_skip_when_no_watchlist(self, db_session: Session, settings: Settings) -> None:
        """監視銘柄がなければ return する。"""
        _seed_bot_settings(db_session, enabled=True)
        _seed_bot_settings(db_session, emergency_stop_active=False)
        # watchlist は空
        loop = TradingLoop(settings)
        loop._execute_cycle(db_session)


class _DummyResult:
    def __init__(self, signal: str) -> None:
        self.signal = signal
        self.latest_price = 100.0
        self.strategy_name = "test"


class _DummyTradingService:
    def __init__(self, *, repo=None, broker_qty: float = 0.0) -> None:
        self.calls = 0
        self.analytics = type("Analytics", (), {
            "repo": repo,
            "get_open_lot_qty": lambda _self, _sym, _dir, **_: 0.0,
        })()
        self.broker = type("Broker", (), {
            "get_positions": lambda _self: type(
                "Resp", (), {"status": "ok", "positions": []},
            )(),
            "get_orders": lambda _self, history=False: type(
                "Resp", (), {"status": "ok", "orders": []},
            )(),
        })()

    def place_order(self, _request) -> object:
        self.calls += 1
        return type(
            "Resp",
            (),
            {"status": "FILLED", "filled_qty": _request.qty, "message": "ok"},
        )()


def _signal_kwargs(
    db_session: Session,
    *,
    symbol: str = "US.AAPL",
    positions: Optional[dict] = None,
) -> dict:
    return {
        "symbol": symbol,
        "positions_all": positions or {},
        "open_order_rows": [],
        "db": db_session,
        "cooldown_minutes": 0,
    }


class TestTradingLoopBuyBlock:
    """終了前自動決済後の買い注文抑止テスト。"""

    def test_execute_signal_blocks_buy_when_guard_enabled(
        self, db_session: Session, settings: Settings,
    ) -> None:
        """block_auto_entry=True の場合、BUY シグナルでは発注しない。"""
        svc = _DummyTradingService()
        loop = TradingLoop(settings)
        loop._execute_signal(
            result=_DummyResult("BUY"),
            order_params={"qty": 10},
            long_ok=True,
            short_ok=True,
            trading_svc=svc,
            paper_eth_mode=False,
            block_auto_entry=True,
            strategy_name="ORB",
            strategy_type="orb",
            **_signal_kwargs(db_session),
        )
        assert svc.calls == 0

    def test_execute_signal_blocks_sell_when_guard_enabled(
        self, db_session: Session, settings: Settings,
    ) -> None:
        """block_auto_entry=True の場合、SELL シグナルでも発注しない。"""
        svc = _DummyTradingService()
        loop = TradingLoop(settings)
        loop._execute_signal(
            result=_DummyResult("SELL"),
            order_params={"qty": 10},
            long_ok=True,
            short_ok=True,
            trading_svc=svc,
            paper_eth_mode=False,
            block_auto_entry=True,
            strategy_name="ORB",
            strategy_type="orb",
            **_signal_kwargs(db_session, symbol="US.AMD"),
        )
        assert svc.calls == 0


class TestTradingLoopEntryGuards:
    """二重エントリー・既存ポジション決済のトレーダーシナリオ。"""

    def test_sell_closes_long_when_holding_long(
        self, db_session: Session, settings: Settings,
    ) -> None:
        """ロング保有中の SELL は新規ショートではなくロング決済。"""
        svc = _DummyTradingService()
        loop = TradingLoop(settings)
        positions = {"US.AAPL": SimpleNamespace(symbol="US.AAPL", qty=10.0)}
        loop._execute_signal(
            result=_DummyResult("SELL"),
            order_params={"qty": 10},
            long_ok=True,
            short_ok=True,
            trading_svc=svc,
            strategy_name="ORB",
            strategy_type="orb",
            **_signal_kwargs(db_session, positions=positions),
        )
        assert svc.calls == 1

    def test_skips_short_when_recent_short_fill_exists(
        self, db_session: Session, settings: Settings, monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """直近ショート建玉がある場合は再ショートしない。"""
        from app.repositories.trade_analytics_repository import TradeAnalyticsRepository

        repo = TradeAnalyticsRepository(db_session)
        monkeypatch.setattr(
            repo,
            "has_recent_entry_fill",
            lambda _sym, _side, within_seconds=120: True,
        )
        svc = _DummyTradingService(repo=repo)
        loop = TradingLoop(settings)
        loop._execute_signal(
            result=_DummyResult("SELL"),
            order_params={"qty": 3},
            long_ok=True,
            short_ok=True,
            trading_svc=svc,
            strategy_name="ORB",
            strategy_type="orb",
            **_signal_kwargs(db_session, symbol="US.SOFI"),
        )
        assert svc.calls == 0

    def test_skips_second_signal_same_symbol_in_cycle(
        self, db_session: Session, settings: Settings,
    ) -> None:
        """同一サイクルで銘柄あたり1シグナルだけ実行する。"""
        targets = [
            {"symbol": "US.SOFI", "strategy_name": "a"},
            {"symbol": "US.SOFI", "strategy_name": "b"},
        ]
        results = [
            type("R", (), {"signal": "BUY", "score": 0.3})(),
            type("R", (), {"signal": "BUY", "score": 0.8})(),
        ]
        picked = TradingLoop._pick_one_signal_per_symbol(targets, results)
        assert len(picked) == 1
        assert picked[0][0]["strategy_name"] == "b"
