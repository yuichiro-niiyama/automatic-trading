"""シグナル評価・注文・リスク管理を継続実行するバックグラウンド取引ループ。"""

from typing import Optional

import asyncio
import logging
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace

from app.core.config import Settings, get_settings
from app.core.database import SessionLocal
from app.repositories.bot_setting_repository import BotSettingRepository
from app.repositories.system_setting_repository import SystemSettingRepository
from app.repositories.paper_position_repository import PaperPositionRepository
from app.repositories.strategy_config_repository import StrategyConfigRepository
from app.repositories.strategy_set_repository import (
    StrategySetRepository,
    StrategySetStrategyRepository,
    StrategySetSymbolRepository,
)
from app.repositories.watchlist_repository import WatchlistRepository
from app.core.trading_constants import AUTO_SCHEDULE_INTERVAL_SEC, DEFAULT_CYCLE_INTERVAL_SEC, USMarketSession
from app.factories.broker_factory import BrokerFactory
from app.services.broker_order_helpers import filter_open_orders
from app.services.cache_service import setting_cache
from app.services.risk_service import RiskService, RuntimeRiskSnapshot
from app.services.signal_service import SignalService
from app.services.trading_mode_policy import TradingModePolicy
from app.services import entry_attribution
from app.services.order_sizing import resolve_order_qty
from app.services.symbol_exposure_guard import SymbolExposureGuard
from app.services.trade_analytics_service import TradeAnalyticsService
from app.services.trading_service import TradingService
from app.schemas.order import OrderRequest

logger = logging.getLogger(__name__)

DEFAULT_CYCLE_INTERVAL = DEFAULT_CYCLE_INTERVAL_SEC
AUTO_SCHEDULE_INTERVAL = AUTO_SCHEDULE_INTERVAL_SEC
JST = timezone(timedelta(hours=9))


class TradingLoop:
    """バックグラウンドでシグナル評価・注文・リスク管理の取引サイクルを継続実行する。

    シングルトンとして ``trading_loop`` モジュール変数で共有し、
    main.py の起動時および API から start/stop を制御する。
    スケジューラーはアプリ起動時に独立起動し、取引ループとは別ライフサイクルで動作する。
    """

    def __init__(self, settings: Optional[Settings] = None) -> None:
        """
        Args:
            settings: アプリケーション設定。省略時は get_settings() から取得。
        """
        self.settings = settings or get_settings()
        self._stop_event = asyncio.Event()
        self._scheduler_stop_event = asyncio.Event()
        self._running = False
        self._task: asyncio.Optional[Task] = None
        self._scheduler_task: asyncio.Optional[Task] = None
        self._auto_close_done = False
        self._placed_minute_keys: set[str] = set()
        self._placed_minute_bucket = ""
        self._cycle_entry_keys: set[tuple[str, str]] = set()

    @property
    def is_running(self) -> bool:
        """ループが実行中かを返す。

        Returns:
            取引ループがバックグラウンドで実行中なら True。
        """
        return self._running

    # ------------------------------------------------------------------
    # スケジューラー（アプリ起動時に独立起動）
    # ------------------------------------------------------------------

    async def start_scheduler(self) -> None:
        """自動開始/終了スケジューラーを起動する。

        アプリ起動時に lifespan から一度だけ呼ばれる。
        既に起動済みの場合は何もしない。
        """
        if self._scheduler_task is not None and not self._scheduler_task.done():
            return
        self._scheduler_stop_event.clear()
        self._scheduler_task = asyncio.create_task(self._auto_scheduler())
        logger.info("Auto-scheduler started")

    async def stop_scheduler(self) -> None:
        """スケジューラーを停止する。アプリ終了時に呼ばれる。"""
        if self._scheduler_task is None:
            return
        self._scheduler_stop_event.set()
        self._scheduler_task.cancel()
        try:
            await self._scheduler_task
        except asyncio.CancelledError:
            pass
        self._scheduler_task = None
        logger.info("Auto-scheduler stopped")

    # ------------------------------------------------------------------
    # 取引ループ制御（API / スケジューラー両方から呼ばれる）
    # ------------------------------------------------------------------

    async def start(self) -> None:
        """取引ループを開始する。既に実行中の場合は何もしない。

        手動開始（API）およびスケジューラーからの自動開始の両方で使われる。
        """
        if self._running:
            return
        self._running = True
        self._stop_event.clear()
        self._auto_close_done = False
        self._task = asyncio.create_task(self._run())
        logger.info("Trading loop started")

    async def stop(self) -> None:
        """取引ループを停止する。スケジューラーは継続して動作する。

        手動停止（API）およびスケジューラーからの自動停止の両方で使われる。
        """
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
        self._task = None
        logger.info("Trading loop stopped")

    # ------------------------------------------------------------------
    # auto scheduler (private)
    # ------------------------------------------------------------------

    async def _auto_scheduler(self) -> None:
        """自動開始/終了を管理するスケジューラー。

        30秒間隔で BotSetting を読み、設定された開始時刻・終了時刻に応じて
        取引ループの開始/停止と終了前の自動ポジション決済を実行する。
        日またぎセッション（例: 23:30〜06:00）にも対応。

        このコルーチンはスケジューラー用の ``_scheduler_stop_event`` で停止制御され、
        取引ループの ``_stop_event`` とは独立している。

        Raises:
            内部例外はすべて捕捉しログ出力する（スケジューラーは停止しない）。
        """
        while not self._scheduler_stop_event.is_set():
            try:
                db = SessionLocal()
                try:
                    setting = setting_cache.get("bot_setting")
                    if setting is None:
                        setting = BotSettingRepository(db).get_latest()
                        # キャッシュ越しに別セッションへ持ち越すため、現セッションから切り離す。
                        # 後続の commit による属性 expire と close 後の DetachedInstanceError を防ぐ。
                        db.expunge(setting)
                        setting_cache.put("bot_setting", setting)
                    if setting.auto_start_enabled and setting.auto_start_time and setting.auto_end_time:
                        now_jst = datetime.now(JST)
                        current_minutes = now_jst.hour * 60 + now_jst.minute
                        start_minutes = self._parse_time(setting.auto_start_time)
                        end_minutes = self._parse_time(setting.auto_end_time)

                        # 日またぎセッション対応 (例: 23:30〜06:00)
                        if start_minutes < end_minutes:
                            in_session = start_minutes <= current_minutes < end_minutes
                            after_session = current_minutes >= end_minutes
                        else:
                            in_session = current_minutes >= start_minutes or current_minutes < end_minutes
                            # オーバーナイト: ギャップ中央より後なら「セッション終了後」、
                            # 中央より前なら「セッション開始待ち」と判定する
                            gap_mid = (end_minutes + start_minutes) / 2
                            if end_minutes <= current_minutes < start_minutes:
                                after_session = current_minutes < gap_mid
                            else:
                                after_session = False

                        if in_session:
                            # 取引時間帯: ループが停止していれば開始
                            if not self._running:
                                logger.info("Auto-start: JST %s (session %s-%s)",
                                            now_jst.strftime("%H:%M"),
                                            setting.auto_start_time,
                                            setting.auto_end_time)
                                await self.start()
                            # end までの残り時間（分）
                            if current_minutes < end_minutes:
                                to_end = end_minutes - current_minutes
                            else:
                                to_end = (1440 - current_minutes) + end_minutes
                            # セッション開始直後は自動決済フラグをリセット
                            if self._auto_close_done and to_end > setting.auto_close_minutes:
                                self._auto_close_done = False
                            # 終了前の自動決済
                            if setting.auto_close_before_end and not self._auto_close_done:
                                if to_end <= setting.auto_close_minutes:
                                    logger.info("Auto-close positions before session end (%d min left)", to_end)
                                    self._auto_close_positions(db)
                                    self._auto_close_done = True
                        elif after_session and not in_session:
                            # 取引時間外: ループが実行中なら停止
                            if self._running:
                                logger.info("Auto-stop: JST %s (session %s-%s ended)",
                                            now_jst.strftime("%H:%M"),
                                            setting.auto_start_time,
                                            setting.auto_end_time)
                                if setting.auto_close_before_end and not self._auto_close_done:
                                    self._auto_close_positions(db)
                                await self.stop()
                finally:
                    db.close()
            except Exception:
                logger.exception("Auto-scheduler error")

            try:
                await asyncio.wait_for(self._scheduler_stop_event.wait(), timeout=AUTO_SCHEDULE_INTERVAL)
                break
            except asyncio.TimeoutError:
                pass

    def _auto_close_positions(self, db) -> None:
        """全保有ポジションを成行決済する。

        Args:
            db: この操作で使用する SQLAlchemy セッション。
        """
        try:
            svc = TradingService(db, self.settings)
            result = svc.close_all_positions(reason="auto_session_close")
            logger.info(
                "Auto-close: %s closed, %s failed. Symbols: %s",
                result["closed_count"], result["failed_count"], result.get("closed_symbols", []),
            )
        except Exception:
            logger.exception("Auto-close failed")

    @staticmethod
    def _parse_time(time_str: str) -> int:
        """HH:MM 形式の文字列を分単位の整数に変換する。

        Args:
            time_str: "HH:MM" 形式の時刻文字列。

        Returns:
            0時からの経過分数（0〜1439）。
        """
        parts = time_str.split(":")
        return int(parts[0]) * 60 + int(parts[1])

    # ------------------------------------------------------------------
    # private — 取引サイクル
    # ------------------------------------------------------------------

    async def _run(self) -> None:
        """メインループ。停止シグナルが立つまで _execute_cycle を繰り返す。

        Raises:
            内部例外はすべて捕捉しログ出力する（ループは継続）。
        """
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

    @staticmethod
    def _is_rth() -> bool:
        """現在が米国通常取引時間（RTH）かを返す。"""
        return USMarketSession.is_rth()

    @staticmethod
    def _is_eth() -> bool:
        """現在が米国拡張時間（ETH）かを返す。"""
        return USMarketSession.is_eth()

    def _execute_cycle(self, db) -> None:
        """1サイクルの取引処理。

        有効な監視銘柄に対してシグナル評価→注文→リスク管理を実行する。
        Bot が無効または緊急停止中は何もせずに戻る。

        Args:
            db: このサイクルで使用する SQLAlchemy セッション。

        Raises:
            内部例外はすべて捕捉しログ出力する（サイクルは継続）。
        """
        try:
            repaired = TradingService(db, self.settings).repair_pending_close_fills()
            if repaired:
                db.commit()
                logger.info("Repaired %s pending close fill(s) in analytics.", repaired)
        except Exception:
            logger.exception("repair_pending_close_fills failed")

        # キャッシュ越しに別セッションへ持ち越すため、ORM オブジェクトはロード直後に
        # 現セッションから切り離す（expunge）。これにより、後続の commit による属性 expire と
        # close 後の DetachedInstanceError を防ぐ。
        bot_setting = setting_cache.get("bot_setting")
        if bot_setting is None:
            bot_setting = BotSettingRepository(db).get_latest()
            db.expunge(bot_setting)
            setting_cache.put("bot_setting", bot_setting)

        system_setting = setting_cache.get("system_setting")
        if system_setting is None:
            system_setting = SystemSettingRepository(db).get_latest()
            db.expunge(system_setting)
            setting_cache.put("system_setting", system_setting)
        if not bot_setting.enabled:
            return

        if bot_setting.emergency_stop_active:
            return

        # アクティブな戦略セットがあればそれを参照、なければグローバル設定
        active_set = setting_cache.get("active_strategy_set")
        if active_set is None:
            active_set = StrategySetRepository(db).get_active()
            if active_set is not None:
                db.expunge(active_set)
            setting_cache.put("active_strategy_set", active_set)

        if active_set is not None:
            # 戦略セット使用: セットの銘柄リストと戦略リストを構築
            watchlist = TradingLoop._build_watchlist_from_set(active_set)
            strategies = TradingLoop._build_strategies_from_set(active_set)
            if not watchlist:
                return
        else:
            # 後方互換: 全グローバル設定を使用（有効/無効はセット側で管理）
            watchlist = setting_cache.get("watchlist_all")
            if watchlist is None:
                watchlist = WatchlistRepository(db).get_all()
                for w in watchlist:
                    db.expunge(w)
                setting_cache.put("watchlist_all", watchlist)
            if not watchlist:
                return

            strategies = setting_cache.get("strategies_all")
            if strategies is None:
                strategies = StrategyConfigRepository(db).get_all()
                for s in strategies:
                    db.expunge(s)
                setting_cache.put("strategies_all", strategies)

        if not strategies:
            return

        # moomoo から最新ポジションを直接取得（ローカルDB不使用）
        broker = BrokerFactory.create(self.settings, db_system=system_setting)
        positions_all, price_by_symbol, broker_positions_rows = self._snapshot_positions(
            broker.get_positions(),
        )
        excluded_symbols = PaperPositionRepository(
            db,
            trading_mode=system_setting.trading_mode,
        ).get_auto_trade_disabled_symbols()

        available_cash: Optional[float] = None
        total_assets_decimal = None
        account = broker.get_account_information(currency="USD")
        if account.status == "ok" and account.funds:
            funds = account.funds[0]
            cash_raw = funds.get("available_cash") or funds.get("cash", 0) or 0
            try:
                available_cash = float(cash_raw)
            except (TypeError, ValueError):
                available_cash = None
            try:
                total_assets_decimal = Decimal(str(funds.get("total_assets", 0) or 0))
            except Exception:
                total_assets_decimal = None

        mode_policy = TradingModePolicy(system_setting.trading_mode, broker)
        paper_eth_mode = False
        if system_setting.trading_mode == "paper":
            if USMarketSession.is_rth():
                paper_eth_mode = False
            elif mode_policy.allows_paper_eth_trading() and USMarketSession.is_eth():
                paper_eth_mode = True
            else:
                return

        risk_snapshot = RuntimeRiskSnapshot(
            broker_positions=broker_positions_rows,
            total_assets=total_assets_decimal,
            excluded_symbols=excluded_symbols,
        )
        risk_svc = RiskService(db, self.settings, broker=broker, runtime_snapshot=risk_snapshot)
        signal_svc = SignalService(self.settings, profile=broker.profile)
        analytics = TradeAnalyticsService(db)
        block_auto_entry = bool(bot_setting.auto_close_before_end and self._auto_close_done)
        cooldown_min = int(bot_setting.entry_cooldown_after_stop_loss_min or 0)
        self._cycle_entry_keys.clear()

        # 損切・利確をシグナル評価より先に実行（決済前の新規エントリーを防ぐ）
        managed_symbols = [s for s in positions_all if s not in excluded_symbols]
        if managed_symbols:
            try:
                risk_svc.evaluate_positions()
            except Exception:
                logger.exception("Risk evaluation failed")

        positions_all, price_by_symbol, broker_positions_rows = self._snapshot_positions(
            broker.get_positions(),
        )
        open_orders_resp = broker.get_orders(history=False)
        open_order_rows = (
            filter_open_orders(open_orders_resp.orders)
            if open_orders_resp.status == "ok" else []
        )
        trading_snapshot = TradingService.RuntimeTradingSnapshot(
            price_by_symbol=price_by_symbol,
            available_cash=available_cash,
            open_order_rows=open_order_rows,
        )
        trading_svc = TradingService(
            db,
            self.settings,
            broker=broker,
            risk_service=risk_svc,
            runtime_snapshot=trading_snapshot,
        )

        # 全銘柄×全戦略のシグナル評価リクエストを収集し、一括でローソク足取得
        eval_requests: list[dict] = []
        eval_targets: list[dict] = []
        long_ok = bot_setting is None or bot_setting.long_enabled
        short_ok = bot_setting is None or bot_setting.short_enabled
        for item in watchlist:
            if item.symbol in excluded_symbols:
                continue
            for st in strategies:
                ktype = st.parameters.get("ktype", "K_5M")
                strategy_type = st.strategy_type
                req: dict = {
                    "symbol": item.symbol,
                    "strategy_name": st.name,
                    "strategy_type": strategy_type,
                    "ktype": ktype,
                }
                # 戦略パラメータをすべて伝播
                req.update(st.parameters)
                eval_requests.append(req)
                eval_targets.append({
                    "symbol": item.symbol,
                    "long_ok": long_ok,
                    "short_ok": short_ok,
                    "order_params": dict(st.parameters),
                    "strategy_name": st.name,
                    "strategy_type": strategy_type,
                })

        if eval_requests:
            try:
                results = signal_svc.evaluate_batch(eval_requests)
            except Exception:
                logger.exception("Batch signal evaluation failed")
                results = []

            actionable = self._pick_one_signal_per_symbol(eval_targets, results)

            for tgt, result in actionable:
                try:
                    minute_key = datetime.now(timezone.utc).strftime("%Y%m%d%H%M")
                    if result.signal in ("BUY", "SELL"):
                        analytics.record(
                            f"SIGNAL_{result.signal}",
                            symbol=tgt["symbol"],
                            strategy_name=tgt["strategy_name"],
                            strategy_type=tgt["strategy_type"],
                            signal=result.signal,
                            score=result.score,
                            price=result.latest_price,
                            trading_mode=trading_svc.trading_mode,
                            message=result.message,
                            idempotency_key=TradeAnalyticsService.signal_idempotency_key(
                                result.signal, tgt["symbol"], tgt["strategy_name"], minute_key,
                            ),
                            details={"strategy_name": result.strategy_name},
                        )
                    self._execute_signal(
                        tgt["symbol"],
                        result,
                        tgt["order_params"],
                        tgt["long_ok"],
                        tgt["short_ok"],
                        trading_svc,
                        paper_eth_mode,
                        block_auto_entry,
                        positions_all=positions_all,
                        open_order_rows=open_order_rows,
                        db=db,
                        cooldown_minutes=cooldown_min,
                        bot_setting=bot_setting,
                        strategy_name=tgt["strategy_name"],
                        strategy_type=tgt["strategy_type"],
                    )
                except Exception:
                    logger.exception("Error processing signal for %s", tgt.get("symbol", "?"))

            # シグナルは記録するが発注しない（集約で落ちた戦略）
            actionable_keys = {
                (t["symbol"], t["strategy_name"], result.signal)
                for t, result in actionable
                if result.signal in ("BUY", "SELL")
            }
            for tgt, result in zip(eval_targets, results):
                key = (tgt["symbol"], tgt["strategy_name"], result.signal)
                if result.signal not in ("BUY", "SELL"):
                    continue
                if key in actionable_keys:
                    continue
                minute_key = datetime.now(timezone.utc).strftime("%Y%m%d%H%M")
                analytics.record(
                    f"SIGNAL_{result.signal}",
                    symbol=tgt["symbol"],
                    strategy_name=tgt["strategy_name"],
                    strategy_type=tgt["strategy_type"],
                    signal=result.signal,
                    score=result.score,
                    price=result.latest_price,
                    trading_mode=trading_svc.trading_mode,
                    message=result.message,
                    idempotency_key=TradeAnalyticsService.signal_idempotency_key(
                        result.signal, tgt["symbol"], tgt["strategy_name"], minute_key,
                    ),
                    details={"strategy_name": result.strategy_name, "aggregated_out": True},
                )

            for tgt, result in zip(eval_targets, results):
                if result.filtered_signal in ("BUY", "SELL"):
                    minute_key = datetime.now(timezone.utc).strftime("%Y%m%d%H%M")
                    blocked = result.filtered_signal
                    analytics.record(
                        "SIGNAL_FILTERED",
                        symbol=tgt["symbol"],
                        strategy_name=tgt["strategy_name"],
                        strategy_type=tgt["strategy_type"],
                        signal=blocked,
                        score=result.score,
                        price=result.latest_price,
                        trading_mode=trading_svc.trading_mode,
                        message=result.message,
                        idempotency_key=TradeAnalyticsService.signal_idempotency_key(
                            blocked, tgt["symbol"], tgt["strategy_name"], minute_key,
                        ),
                        details={"strategy_name": result.strategy_name, "filtered": True},
                    )

        try:
            trading_svc.evaluate_pending_orders()
        except Exception:
            logger.exception("Pending order sync failed")

    @staticmethod
    def _build_watchlist_from_set(active_set) -> list:
        """アクティブセットの有効銘柄から watchlist 互換のリストを構築する。

        セット内の enabled フラグでフィルタ済み。WatchlistItem の値をそのまま使用。
        """
        items = [s for s in active_set.symbols if s.enabled]
        result: list = []
        for it in items:
            w = it.watchlist_item
            if w is None:
                continue
            result.append(SimpleNamespace(
                symbol=w.symbol,
                name=w.name,
                market=w.market,
                enabled=True,
            ))
        return result

    @staticmethod
    def _build_strategies_from_set(active_set) -> list:
        """アクティブセットの有効戦略から StrategyConfig 互換のリストを構築する。

        セット内の enabled フラグでフィルタ済み。マスタのパラメータをそのまま使用。
        """
        items = [s for s in active_set.strategies if s.enabled]
        result: list = []
        for it in items:
            cfg = it.strategy_config
            if cfg is None:
                continue
            result.append(SimpleNamespace(
                name=cfg.name,
                strategy_type=cfg.strategy_type,
                parameters=cfg.parameters,
                enabled=True,
            ))
        return result

    @staticmethod
    def _snapshot_positions(broker_resp) -> tuple[dict[str, SimpleNamespace], dict[str, float], Optional[list[dict]]]:
        """ブローカーポジション応答をループ用の辞書に変換する。"""
        positions_all: dict[str, SimpleNamespace] = {}
        price_by_symbol: dict[str, float] = {}
        rows: Optional[list[dict]] = None
        if broker_resp.status == "ok":
            rows = broker_resp.positions
            for bp in broker_resp.positions:
                sym = str(bp.get("code", ""))
                qty = float(bp.get("qty", 0) or 0)
                if qty != 0 and sym:
                    positions_all[sym] = SimpleNamespace(symbol=sym, qty=qty)
                nominal_price = float(bp.get("nominal_price", 0) or 0)
                if sym and nominal_price > 0:
                    price_by_symbol[sym] = nominal_price
        return positions_all, price_by_symbol, rows

    @staticmethod
    def _pick_one_signal_per_symbol(
        eval_targets: list[dict],
        results: list,
    ) -> list[tuple[dict, object]]:
        """銘柄あたり最大1シグナルだけ実行対象にする（二重エントリー防止の最終関門）。"""
        best_by_symbol: dict[str, tuple[dict, object]] = {}
        for tgt, result in zip(eval_targets, results):
            if result.signal not in ("BUY", "SELL"):
                continue
            sym = tgt["symbol"]
            cur = best_by_symbol.get(sym)
            if cur is None or (result.score or 0.0) > (cur[1].score or 0.0):
                best_by_symbol[sym] = (tgt, result)
        return list(best_by_symbol.values())

    def _execute_signal(
        self,
        symbol: str,
        result,
        order_params: dict,
        long_ok: bool,
        short_ok: bool,
        trading_svc,
        paper_eth_mode: bool = False,
        block_auto_entry: bool = False,
        *,
        positions_all: dict[str, SimpleNamespace],
        open_order_rows: list[dict],
        db,
        cooldown_minutes: int = 0,
        bot_setting=None,
        strategy_name: str = "",
        strategy_type: str = "",
    ) -> None:
        """シグナル評価結果に基づいて売買注文を実行する。"""
        guard = SymbolExposureGuard(trading_svc.analytics, trading_svc.broker)
        pos = positions_all.get(symbol)
        broker_qty = float(pos.qty) if pos is not None else guard._fetch_broker_qty(symbol)
        exp = guard.snapshot(symbol, broker_qty=broker_qty, open_order_rows=open_order_rows)
        has_long = exp.has_long
        has_short = exp.has_short
        db_open_short = exp.open_short_lots
        db_open_long = exp.open_long_lots
        order_ctx = {
            "strategy_name": strategy_name or None,
            "strategy_type": strategy_type or None,
            "signal": result.signal,
        }

        now = datetime.now(timezone.utc)
        minute_key = now.strftime("%Y%m%d%H%M")
        if minute_key != self._placed_minute_bucket:
            self._placed_minute_bucket = minute_key
            self._placed_minute_keys.clear()

        order_type = "NORMAL" if paper_eth_mode else "MARKET"
        session = "ETH" if paper_eth_mode else None
        limit_price = float(result.latest_price) if (paper_eth_mode and result.latest_price and result.latest_price > 0) else None
        if paper_eth_mode and (limit_price is None or limit_price <= 0):
            logger.info("Skip ETH order due to missing latest_price: %s", symbol)
            return

        price_usd = float(result.latest_price or limit_price or 0)
        qty = resolve_order_qty(order_params, price_usd=price_usd, bot_setting=bot_setting)
        if qty <= 0 and result.signal in ("BUY", "SELL") and not has_long and not has_short:
            logger.info(
                "Skip auto %s: unresolved qty for %s (price=%s params=%s)",
                result.signal, symbol, price_usd, order_params,
            )
            return

        def _order(side: str, order_qty: float, position_intent: str):
            return trading_svc.place_order(
                OrderRequest(
                    symbol=symbol,
                    side=side,
                    order_type=order_type,
                    limit_price=limit_price,
                    session=session,
                    qty=order_qty,
                    confirmed=True,
                    position_intent=position_intent,  # type: ignore[arg-type]
                    **order_ctx,
                )
            )

        def _mark_entry_placed() -> None:
            """買戻し後の同一分ロング新規を防ぐ。"""
            self._placed_minute_keys.add(f"auto_long_{symbol}_{minute_key}")
            self._placed_minute_keys.add(f"auto_short_{symbol}_{minute_key}")

        if block_auto_entry and result.signal in {"BUY", "SELL"}:
            logger.info("Skip auto %s due to post-auto-close guard: %s", result.signal, symbol)
            return

        def _block_new_entry(side: str) -> bool:
            open_long = guard.snapshot(symbol, broker_qty=broker_qty, open_order_rows=open_order_rows).open_long_lots
            open_short = guard.snapshot(symbol, broker_qty=broker_qty, open_order_rows=open_order_rows).open_short_lots
            if open_long > 1e-9 or open_short > 1e-9:
                logger.info(
                    "Skip auto %s: open lots exist on %s (long=%s short=%s)",
                    side, symbol, open_long, open_short,
                )
                return True
            reason = guard.block_reason_for_new_entry(
                symbol, side, open_order_rows=open_order_rows,
            )
            if reason:
                logger.info("Skip auto %s: %s — %s", side, symbol, reason)
                return True
            return False

        if result.signal == "BUY":
            blocked, reason = entry_attribution.is_entry_blocked(
                symbol,
                db=db,
                cooldown_minutes=cooldown_minutes,
                entry_side="BUY",
            )
            if blocked:
                logger.info("Skip auto BUY due to stop-loss cooldown: %s (%s)", symbol, reason)
                return

        if result.signal == "SELL" and short_ok and not has_long and not has_short:
            blocked, reason = entry_attribution.is_entry_blocked(
                symbol,
                db=db,
                cooldown_minutes=cooldown_minutes,
                entry_side="SELL",
            )
            if blocked:
                logger.info("Skip auto SHORT due to stop-loss cooldown: %s (%s)", symbol, reason)
                return

        def _should_place(action_key: str) -> bool:
            key = f"{action_key}_{symbol}_{minute_key}"
            if key in self._placed_minute_keys:
                return False
            self._placed_minute_keys.add(key)
            return True

        def _track_position(side: str, order_qty: float, resp) -> None:
            """約定後にローカルスナップショットとブローカー建玉を更新し、同一サイクル内の二重エントリーを防ぐ。"""
            nonlocal broker_qty, has_long, has_short, db_open_short
            if resp.status not in {"PENDING", "PARTIAL", "FILLED"}:
                return
            filled = float(resp.filled_qty or order_qty or 0)
            if filled <= 0:
                return
            current_qty = broker_qty
            if side == "BUY":
                new_qty = current_qty + filled
            else:
                new_qty = current_qty - filled
            broker_qty = new_qty
            if abs(new_qty) < 1e-9:
                positions_all.pop(symbol, None)
            else:
                positions_all[symbol] = SimpleNamespace(symbol=symbol, qty=new_qty)
            refreshed = guard.snapshot(symbol, broker_qty=broker_qty, open_order_rows=open_order_rows)
            has_long = refreshed.has_long
            has_short = refreshed.has_short
            db_open_short = refreshed.open_short_lots

        if result.signal == "BUY" and long_ok:
            if has_short:
                short_qty = abs(broker_qty) if broker_qty < 0 else db_open_short
                cover_qty = min(qty, short_qty)
                if cover_qty <= 0:
                    return
                if not _should_place("auto_cover"):
                    return
                resp = _order("BUY", cover_qty, "cover_short")
                _track_position("BUY", cover_qty, resp)
                _mark_entry_placed()
                logger.info(
                    "Auto %s COVER(SHORT) qty=%s status=%s: %s",
                    symbol, cover_qty, resp.status, resp.message,
                )
            elif not has_long:
                cycle_key = (symbol, "LONG")
                if cycle_key in self._cycle_entry_keys:
                    logger.info("Skip auto LONG: already entered this cycle for %s", symbol)
                    return
                if _block_new_entry("BUY"):
                    return
                if not _should_place("auto_long"):
                    return
                resp = _order("BUY", qty, "open_long")
                if resp.status in {"PENDING", "PARTIAL", "FILLED"}:
                    self._cycle_entry_keys.add(cycle_key)
                _track_position("BUY", qty, resp)
                logger.info(
                    "Auto %s LONG(BUY) qty=%s status=%s: %s",
                    symbol, qty, resp.status, resp.message,
                )

        elif result.signal == "SELL" and short_ok:
            if has_long:
                long_qty = broker_qty if broker_qty > 0 else db_open_long
                sell_qty = min(qty, long_qty)
                if not _should_place("auto_sell"):
                    return
                resp = _order("SELL", sell_qty, "close_long")
                _track_position("SELL", sell_qty, resp)
                logger.info(
                    "Auto %s SELL(LONG) qty=%s status=%s: %s",
                    symbol, sell_qty, resp.status, resp.message,
                )
            elif not has_short:
                cycle_key = (symbol, "SHORT")
                if cycle_key in self._cycle_entry_keys:
                    logger.info("Skip auto SHORT: already entered this cycle for %s", symbol)
                    return
                if _block_new_entry("SELL"):
                    return
                if not _should_place("auto_short"):
                    return
                resp = _order("SELL", qty, "open_short")
                if resp.status in {"PENDING", "PARTIAL", "FILLED"}:
                    self._cycle_entry_keys.add(cycle_key)
                _track_position("SELL", qty, resp)
                logger.info(
                    "Auto %s SHORT(SELL) qty=%s status=%s: %s",
                    symbol, qty, resp.status, resp.message,
                )


# アプリ全体で共有するシングルトンインスタンス
trading_loop = TradingLoop()
