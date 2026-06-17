"""1サイクルのシグナル評価・注文・リスク処理。TradingLoop から切り出した。"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from decimal import Decimal
from typing import TYPE_CHECKING, Optional

from app.core.trading_constants import USMarketSession
from app.factories.broker_factory import BrokerFactory
from app.infrastructure.cache import setting_cache
from app.repositories.bot_setting_repository import BotSettingRepository
from app.repositories.paper_position_repository import PaperPositionRepository
from app.repositories.strategy_config_repository import StrategyConfigRepository
from app.repositories.strategy_set_repository import StrategySetRepository
from app.repositories.watchlist_repository import WatchlistRepository
from app.repositories.system_setting_repository import SystemSettingRepository
from app.services.analytics.service import TradeAnalyticsService
from app.services.broker.order_helpers import filter_open_orders
from app.services.signal.service import SignalService
from app.domain.trading_mode_policy import TradingModePolicy
from app.services.trading.loop_helpers import (
    build_strategies_from_set,
    build_watchlist_from_set,
    pick_one_signal_per_symbol,
    snapshot_positions,
)
from app.services.trading.loop_signal import TradingSignalExecutor
from app.services.trading.risk import RiskService, RuntimeRiskSnapshot
from app.services.trading.service import TradingService

if TYPE_CHECKING:
    from app.services.trading.loop import TradingLoop

logger = logging.getLogger(__name__)


class TradingCycleRunner:
    """取引ループの1サイクル実行を担当する。"""

    def __init__(self, loop: TradingLoop) -> None:
        self._loop = loop

    def run(self, db) -> None:
        """1サイクルの取引処理。

        有効な監視銘柄に対してシグナル評価→注文→リスク管理を実行する。
        Bot が無効または緊急停止中は何もせずに戻る。

        Args:
            db: このサイクルで使用する SQLAlchemy セッション。

        Raises:
            内部例外はすべて捕捉しログ出力する（サイクルは継続）。
        """
        try:
            repaired = TradingService(db, self._loop.settings).repair_pending_close_fills()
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
            watchlist = build_watchlist_from_set(active_set)
            strategies = build_strategies_from_set(active_set)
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
        broker = BrokerFactory.create(self._loop.settings, db_system=system_setting)
        positions_all, price_by_symbol, broker_positions_rows = snapshot_positions(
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
        risk_svc = RiskService(db, self._loop.settings, broker=broker, runtime_snapshot=risk_snapshot)
        signal_svc = SignalService(self._loop.settings, profile=broker.profile)
        analytics = TradeAnalyticsService(db)
        block_auto_entry = bool(bot_setting.auto_close_before_end and self._loop._auto_close_done)
        cooldown_min = int(bot_setting.entry_cooldown_after_stop_loss_min or 0)
        self._loop._cycle_entry_keys.clear()

        # 損切・利確をシグナル評価より先に実行（決済前の新規エントリーを防ぐ）
        managed_symbols = [s for s in positions_all if s not in excluded_symbols]
        if managed_symbols:
            try:
                risk_svc.evaluate_positions()
            except Exception:
                logger.exception("Risk evaluation failed")

        positions_all, price_by_symbol, broker_positions_rows = snapshot_positions(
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
            self._loop.settings,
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

            actionable = pick_one_signal_per_symbol(eval_targets, results)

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
                    TradingSignalExecutor(self._loop).execute(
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

