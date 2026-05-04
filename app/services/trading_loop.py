"""シグナル評価・注文・リスク管理を継続実行するバックグラウンド取引ループ。"""

import asyncio
import logging
from datetime import datetime, timezone

from app.core.config import Settings, get_settings
from app.core.database import SessionLocal
from app.repositories.bot_setting_repository import BotSettingRepository
from app.repositories.paper_position_repository import PaperPositionRepository
from app.repositories.risk_state_repository import RiskStateRepository
from app.repositories.strategy_config_repository import StrategyConfigRepository
from app.repositories.watchlist_repository import WatchlistRepository
from app.schemas.order import PaperOrderRequest
from app.services.paper_trading_service import PaperTradingService
from app.services.risk_service import RiskService
from app.services.signal_service import SignalService

logger = logging.getLogger(__name__)

DEFAULT_CYCLE_INTERVAL = 10


class TradingLoop:
    """バックグラウンドでシグナル評価・注文・リスク管理の取引サイクルを継続実行する。

    シングルトンとして `trading_loop` モジュール変数で共有し、
    main.py の起動時および API から start/stop を制御する。
    """

    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or get_settings()
        self._stop_event = asyncio.Event()
        self._running = False
        self._task: asyncio.Task | None = None

    @property
    def is_running(self) -> bool:
        """ループが実行中かを返す。"""
        return self._running

    async def start(self) -> None:
        """取引ループを開始する。既に実行中の場合は何もしない。"""
        if self._running:
            return
        self._running = True
        self._stop_event.clear()
        self._task = asyncio.create_task(self._run())
        logger.info("Trading loop started")

    async def stop(self) -> None:
        """取引ループを停止する。"""
        if not self._running:
            return
        self._running = False
        self._stop_event.set()
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
        logger.info("Trading loop stopped")

    # ------------------------------------------------------------------
    # private
    # ------------------------------------------------------------------

    async def _run(self) -> None:
        """メインループ。停止シグナルが立つまで _execute_cycle を繰り返す。"""
        while not self._stop_event.is_set():
            cycle_start = datetime.now(timezone.utc)
            db = SessionLocal()
            try:
                self._execute_cycle(db)
            except Exception:
                logger.exception("Trading cycle failed")
            finally:
                db.close()

            elapsed = (datetime.now(timezone.utc) - cycle_start).total_seconds()
            wait = max(0, DEFAULT_CYCLE_INTERVAL - elapsed)
            try:
                await asyncio.wait_for(self._stop_event.wait(), timeout=wait)
                break
            except asyncio.TimeoutError:
                pass

    def _execute_cycle(self, db) -> None:
        """1サイクルの取引処理。有効な監視銘柄に対してシグナル評価→注文→リスク管理を実行する。

        Args:
            db: このサイクルで使用する SQLAlchemy セッション。
        """
        bot_setting = BotSettingRepository(db).get_latest()
        if not bot_setting.enabled:
            return

        risk_state = RiskStateRepository(db).get_current()
        if risk_state.emergency_stop_active:
            return

        watchlist = WatchlistRepository(db).get_enabled()
        if not watchlist:
            return

        strategies = StrategyConfigRepository(db).get_by_type("sma_crossover")
        enabled = [s for s in strategies if s.enabled]
        if not enabled:
            return

        position_repo = PaperPositionRepository(db)
        trading_svc = PaperTradingService(db, self.settings)
        signal_svc = SignalService(self.settings)
        risk_svc = RiskService(db, self.settings)

        for item in watchlist:
            try:
                self._process_symbol(
                    item.symbol, enabled, position_repo, trading_svc, signal_svc
                )
            except Exception:
                logger.exception("Error processing %s", item.symbol)

        try:
            risk_svc.evaluate_positions()
        except Exception:
            logger.exception("Risk evaluation failed")

        try:
            trading_svc.evaluate_pending_orders()
        except Exception:
            logger.exception("Pending order sync failed")

    @staticmethod
    def _process_symbol(
        symbol: str,
        strategies,
        position_repo,
        trading_svc,
        signal_svc,
    ) -> None:
        """1銘柄に対して全有効戦略のシグナルを評価し、売買を実行する。

        Args:
            symbol: 対象銘柄コード。
            strategies: 有効な StrategyConfig のリスト。
            position_repo: PaperPositionRepository インスタンス。
            trading_svc: PaperTradingService インスタンス。
            signal_svc: SignalService インスタンス。
        """
        pos = position_repo.get_by_symbol(symbol)
        has_position = pos is not None and pos.qty > 0

        for st in strategies:
            short_window = st.parameters.get("short_window", 5)
            long_window = st.parameters.get("long_window", 20)
            qty = st.parameters.get("qty", 10)
            ktype = st.parameters.get("ktype", "K_DAY")

            result = signal_svc.evaluate(
                symbol=symbol,
                strategy_name=st.name,
                short_window=short_window,
                long_window=long_window,
                ktype=ktype,
            )

            now = datetime.now(timezone.utc)
            minute_key = now.strftime("%Y%m%d%H%M")

            if result.signal == "BUY" and not has_position:
                idem_key = f"auto_buy_{symbol}_{minute_key}"
                resp = trading_svc.place_order(
                    PaperOrderRequest(
                        symbol=symbol,
                        side="BUY",
                        order_type="MARKET",
                        qty=qty,
                        confirmed=True,
                        idempotency_key=idem_key,
                        strategy_name=st.name,
                    )
                )
                logger.info(
                    "Auto %s BUY qty=%s status=%s: %s",
                    symbol, qty, resp.status, resp.message,
                )

            elif result.signal == "SELL" and has_position:
                sell_qty = min(qty, pos.qty)
                idem_key = f"auto_sell_{symbol}_{minute_key}"
                resp = trading_svc.place_order(
                    PaperOrderRequest(
                        symbol=symbol,
                        side="SELL",
                        order_type="MARKET",
                        qty=sell_qty,
                        confirmed=True,
                        idempotency_key=idem_key,
                        strategy_name=st.name,
                    )
                )
                logger.info(
                    "Auto %s SELL qty=%s status=%s: %s",
                    symbol, sell_qty, resp.status, resp.message,
                )


# アプリ全体で共有するシングルトンインスタンス
trading_loop = TradingLoop()
