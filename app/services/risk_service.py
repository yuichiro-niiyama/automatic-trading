from __future__ import annotations

"""リスク管理サービス。

損切・利確の監視、日次最大損失制御、緊急停止を担当する。
"""

from typing import Optional

from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace

from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.trading_constants import RISK_CLOSE_PRICE_DIFF_RATIO, RISK_REJECTED_COOLDOWN_SEC, USMarketSession
from app.factories.broker_factory import BrokerFactory
from app.interfaces.broker_gateway import BrokerGateway
from app.repositories.bot_setting_repository import BotSettingRepository
from app.repositories.paper_position_repository import PaperPositionRepository
from app.repositories.system_setting_repository import SystemSettingRepository
from app.services.audit_service import AuditService
from app.services import entry_attribution
from app.services.trade_analytics_service import TradeAnalyticsService
from app.services.broker_order_helpers import filter_open_orders, map_moomoo_status
from app.services.cache_service import setting_cache
from app.services.notification_service import NotificationEvent, NotificationService
from app.services.pnl_service import PnlService
from app.services.trading_mode_policy import TradingModePolicy


@dataclass
class RiskCheckResult:
    """リスクチェックの結果。"""

    passed: bool
    message: str
    stop_loss_hits: list[dict[str, object]] = field(default_factory=list)
    take_profit_hits: list[dict[str, object]] = field(default_factory=list)
    daily_realized_pl: Decimal = Decimal("0")
    max_daily_loss: Decimal = Decimal("0")
    emergency_stop_active: bool = False


@dataclass
class CloseOrderResult:
    """リスク決済注文の結果。"""

    symbol: str
    status: str
    broker_order_id: Optional[str] = None
    message: str = ""


@dataclass
class EmergencyStopResult:
    """緊急停止の実行結果。"""

    activated: bool
    message: str
    closed_positions: list[str] = field(default_factory=list)


@dataclass
class RuntimeRiskSnapshot:
    """同一サイクル内で共有するブローカースナップショット。"""

    broker_positions: Optional[list[dict]] = None
    total_assets: Optional[Decimal] = None
    excluded_symbols: Optional[set[str]] = None


class RiskService:
    """paper/live 共通のリスク管理サービス。"""

    def __init__(
        self,
        db: Session,
        settings: Settings,
        broker: Optional[BrokerGateway] = None,
        runtime_snapshot: Optional[RuntimeRiskSnapshot] = None,
    ) -> None:
        self.db = db
        self.settings = settings
        self.bot_setting_repo = BotSettingRepository(db)
        self.system_setting_repo = SystemSettingRepository(db)
        system_setting = self.system_setting_repo.get_latest()
        self.trading_mode = system_setting.trading_mode
        self.position_repo = PaperPositionRepository(db, trading_mode=self.trading_mode)
        self.audit = AuditService(db)
        self.analytics = TradeAnalyticsService(db)
        self.broker = broker or BrokerFactory.create(settings, db_system=system_setting)
        self.mode_policy = TradingModePolicy(self.trading_mode, self.broker)
        self.notification = NotificationService()
        self.runtime_snapshot = runtime_snapshot
        self._rejected_close_at: dict[str, datetime] = {}

    def _resolve_entry_attribution(self, symbol: str) -> Optional[dict[str, Optional[str]]]:
        """損切・利確記録用にエントリー戦略を解決する。"""
        entry = entry_attribution.get_entry(symbol)
        if entry and entry.get("strategy_name"):
            return entry
        looked = self.analytics.lookup_entry_strategy(symbol)
        if looked and looked.get("strategy_name"):
            return looked
        return entry or looked

    # ------------------------------------------------------------------
    # moomoo 直参照ヘルパー
    # ------------------------------------------------------------------

    def _fetch_broker_positions(self) -> list[SimpleNamespace]:
        """moomoo から最新ポジションを取得し、SimpleNamespace のリストで返す。

        moomoo の position_list_query（refresh_cache=True）を正とし、
        ローカルDBの paper_positions は参照しない。

        Returns:
            ポジション情報オブジェクトのリスト。各要素は symbol, qty, avg_cost_price,
            nominal_price, position_id 属性を持つ。
        """
        broker_rows: list[dict]
        if self.runtime_snapshot is not None and self.runtime_snapshot.broker_positions is not None:
            broker_rows = self.runtime_snapshot.broker_positions
        else:
            resp = self.broker.get_positions()
            if resp.status != "ok":
                return []
            broker_rows = resp.positions

        result: list[SimpleNamespace] = []
        for bp in broker_rows:
            qty = float(bp.get("qty", 0) or 0)
            if qty == 0:
                continue
            nominal = float(bp.get("nominal_price", 0) or 0)
            result.append(SimpleNamespace(
                symbol=str(bp.get("code", "")),
                qty=qty,
                avg_cost_price=Decimal(str(bp.get("cost_price", 0) or 0)),
                nominal_price=nominal if nominal > 0 else 0.0,
                position_id=str(bp.get("position_id", bp.get("code", ""))),
            ))
        return result

    # ------------------------------------------------------------------
    # 緊急停止
    # ------------------------------------------------------------------

    def activate_emergency_stop(self, reason: str) -> EmergencyStopResult:
        """緊急停止を有効化し、全ポジションを成行決済する。

        Args:
            reason: 停止理由。

        Returns:
            実行結果（クローズされたポジション一覧を含む）。
        """
        state = self.bot_setting_repo.get_latest()
        if state.emergency_stop_active:
            return EmergencyStopResult(activated=False, message="Emergency stop is already active.")

        state.emergency_stop_active = True
        state.emergency_stop_reason = reason
        self.bot_setting_repo.update(state)
        setting_cache.invalidate("bot_setting")

        self.audit.log("EMERGENCY_STOP_ACTIVATED", "bot_setting", str(state.id), {"reason": reason})
        self.notification.notify(
            NotificationEvent.EMERGENCY_STOP_ACTIVATED,
            f"Emergency stop activated: {reason}",
            {"reason": reason},
        )

        # 全ポジションを成行でクローズ（moomoo 直参照、nominal_price 使用）
        closed: list[str] = []
        positions = self._fetch_broker_positions()
        for pos in positions:
            current_price = pos.nominal_price
            if current_price <= 0:
                continue
            order = self._create_close_order(pos, current_price)
            if order.status == "FILLED":
                closed.append(pos.symbol)

        return EmergencyStopResult(
            activated=True,
            message=f"Emergency stop activated: {reason}",
            closed_positions=closed,
        )

    def deactivate_emergency_stop(self) -> EmergencyStopResult:
        """緊急停止を解除する。

        Returns:
            実行結果。
        """
        state = self.bot_setting_repo.get_latest()
        if not state.emergency_stop_active:
            return EmergencyStopResult(activated=False, message="Emergency stop is not active.")
        state.emergency_stop_active = False
        state.emergency_stop_reason = None
        self.bot_setting_repo.update(state)
        setting_cache.invalidate("bot_setting")
        self.audit.log("EMERGENCY_STOP_DEACTIVATED", "bot_setting", str(state.id))
        return EmergencyStopResult(activated=False, message="Emergency stop deactivated.")

    def is_emergency_stop_active(self) -> bool:
        """緊急停止が有効かを返す。

        Returns:
            緊急停止中なら True。
        """
        return self.bot_setting_repo.get_latest().emergency_stop_active

    # ------------------------------------------------------------------
    # リスクチェック（注文前）
    # ------------------------------------------------------------------

    def check_before_order(
        self,
        symbol: str = "",
        investment_amount: Decimal = Decimal("0"),
        side: str = "BUY",
    ) -> RiskCheckResult:
        """注文発行前のリスクチェック。

        緊急停止中、日次損失上限超過、ポジション数上限、資金配分上限を検証する。

        Args:
            symbol: 発注対象銘柄（ポジション数・資金配分チェック用）。
            investment_amount: 想定投資額（資金配分チェック用）。
            side: 売買方向（BUY / SELL）。

        Returns:
            RiskCheckResult。
        """
        blocked, reason = entry_attribution.is_entry_blocked(symbol)
        if blocked and side == "BUY":
            return RiskCheckResult(
                passed=False,
                message=reason,
                emergency_stop_active=False,
            )
        state = self.bot_setting_repo.get_latest()
        bot_setting = self.bot_setting_repo.get_latest()

        max_daily_loss = bot_setting.max_daily_loss if bot_setting else Decimal("0")
        daily_pl = self._compute_daily_realized_pl()

        if state.emergency_stop_active:
            return RiskCheckResult(
                passed=False,
                message=f"Emergency stop active: {state.emergency_stop_reason or 'no reason given'}",
                daily_realized_pl=daily_pl,
                max_daily_loss=max_daily_loss,
                emergency_stop_active=True,
            )

        if max_daily_loss > 0 and daily_pl <= -max_daily_loss:
            return RiskCheckResult(
                passed=False,
                message=f"Daily loss limit exceeded: PL {daily_pl}, limit -{max_daily_loss}",
                daily_realized_pl=daily_pl,
                max_daily_loss=max_daily_loss,
                emergency_stop_active=False,
            )

        result = self._check_position_limit(symbol)
        if result is not None:
            return result

        result = self._check_no_pyramiding(symbol, side)
        if result is not None:
            return result

        result = self._check_capital_allocation(symbol, investment_amount)
        if result is not None:
            return result

        return RiskCheckResult(
            passed=True,
            message="ok",
            daily_realized_pl=daily_pl,
            max_daily_loss=max_daily_loss,
            emergency_stop_active=False,
        )

    # ------------------------------------------------------------------
    # 損切・利確チェック（ポジション監視用）
    # ------------------------------------------------------------------

    def evaluate_positions(self) -> RiskCheckResult:
        """全保有ポジションを現在価格で評価し、損切・利確判定を行う。

        買いポジション（qty>0）と空売りポジション（qty<0）で
        異なる損切・利確ライン（stop_loss_pct / stop_loss_pct_short 等）を適用する。
        閾値に達したポジションは自動で成行決済注文を生成する。

        Returns:
            チェック結果。stop_loss_hits / take_profit_hits にヒット一覧、
            daily_realized_pl に本日の実現損益、emergency_stop_active に緊急停止状態を含む。
        """
        bot_setting = self.bot_setting_repo.get_latest()
        tp_long = float(bot_setting.take_profit_pct) if bot_setting else 0.0
        sl_long = float(bot_setting.stop_loss_pct) if bot_setting else 0.0
        tp_short = float(bot_setting.take_profit_pct_short) if bot_setting else 0.0
        sl_short = float(bot_setting.stop_loss_pct_short) if bot_setting else 0.0

        positions = self._fetch_broker_positions()  # moomoo 直参照（nominal_price 含む）
        excluded_symbols = self.runtime_snapshot.excluded_symbols if self.runtime_snapshot else None
        if excluded_symbols is None:
            excluded_symbols = self.position_repo.get_auto_trade_disabled_symbols()
        stop_loss_hits: list[dict[str, object]] = []
        take_profit_hits: list[dict[str, object]] = []

        for pos in positions:
            if excluded_symbols and pos.symbol in excluded_symbols:
                continue

            # moomoo の nominal_price を現在価格として使用
            current_price = pos.nominal_price
            if current_price <= 0:
                continue

            cost = float(pos.avg_cost_price)

            if pos.qty > 0:
                # 買いポジション: 価格上昇で利益
                change_pct = (current_price - cost) / cost * 100
                sl_pct = sl_long
                tp_pct = tp_long
                pos_type = "long"
            else:
                # 空売りポジション: 価格下落で利益（change_pct の符号を反転）
                change_pct = (cost - current_price) / cost * 100
                sl_pct = sl_short
                tp_pct = tp_short
                pos_type = "short"

            if sl_pct > 0 and change_pct <= -sl_pct:
                self._recycle_pending_close_order(pos.symbol, current_price)
                if self._has_pending_close(pos.symbol) or self._has_recent_rejected_close(pos.symbol):
                    continue
                close_order = self._create_close_order(pos, current_price, f"Stop Loss ({round(change_pct, 1)}%)")
                if close_order.status in {"PENDING", "PARTIAL", "FILLED"}:
                    stop_loss_hits.append({
                        "symbol": pos.symbol, "qty": abs(pos.qty), "pos_type": pos_type,
                        "cost": float(pos.avg_cost_price), "current": current_price,
                        "change_pct": round(change_pct, 2), "threshold_pct": sl_pct,
                    })
                    entry = self._resolve_entry_attribution(pos.symbol)
                    entry_name = entry.get("strategy_name") if entry else None
                    entry_type = entry.get("strategy_type") if entry else None
                    sl_details = {
                        "symbol": pos.symbol, "qty": pos.qty, "pos_type": pos_type,
                        "price": current_price, "change_pct": round(change_pct, 2),
                    }
                    sl_closed = self.analytics.plan_closed_lots_for_symbol(
                        symbol=pos.symbol,
                        direction=pos_type,
                        close_qty=float(abs(pos.qty)),
                    )
                    if sl_closed:
                        sl_details["closed_lots"] = sl_closed
                    if entry_name:
                        sl_details["strategy_name"] = entry_name
                        sl_details["entry_strategy_name"] = entry_name
                    if entry_type:
                        sl_details["strategy_type"] = entry_type
                    self.audit.log("STOP_LOSS_TRIGGERED", "position", pos.position_id, sl_details)
                    self.analytics.record(
                        "STOP_LOSS_TRIGGERED",
                        symbol=pos.symbol,
                        strategy_name=entry_name,
                        strategy_type=entry_type,
                        side="SELL" if pos_type == "long" else "BUY",
                        qty=abs(pos.qty),
                        price=current_price,
                        change_pct=round(change_pct, 2),
                        trading_mode=self.trading_mode,
                        idempotency_key=TradeAnalyticsService.exit_idempotency_key(
                            "STOP_LOSS_TRIGGERED", str(pos.position_id),
                        ),
                        details=sl_details,
                    )
                    cooldown_min = int(bot_setting.entry_cooldown_after_stop_loss_min or 0)
                    if cooldown_min > 0:
                        entry_attribution.record_stop_loss(
                            pos.symbol,
                            cooldown_minutes=cooldown_min,
                            blocked_entry_side="BUY" if pos_type == "long" else "SELL",
                        )
                    self.notification.notify(
                        NotificationEvent.STOP_LOSS_TRIGGERED,
                        f"Stop loss [{pos_type}]: {pos.symbol} {abs(pos.qty)}株 @ {current_price} ({round(change_pct, 2)}%)",
                        {"symbol": pos.symbol, "qty": abs(pos.qty), "pos_type": pos_type, "price": current_price},
                    )
            elif tp_pct > 0 and change_pct >= tp_pct:
                self._recycle_pending_close_order(pos.symbol, current_price)
                if self._has_pending_close(pos.symbol) or self._has_recent_rejected_close(pos.symbol):
                    continue
                close_order = self._create_close_order(pos, current_price, f"Take Profit (+{round(change_pct, 1)}%)")
                if close_order.status in {"PENDING", "PARTIAL", "FILLED"}:
                    take_profit_hits.append({
                        "symbol": pos.symbol, "qty": abs(pos.qty), "pos_type": pos_type,
                        "cost": float(pos.avg_cost_price), "current": current_price,
                        "change_pct": round(change_pct, 2), "threshold_pct": tp_pct,
                    })
                    entry = self._resolve_entry_attribution(pos.symbol)
                    entry_name = entry.get("strategy_name") if entry else None
                    entry_type = entry.get("strategy_type") if entry else None
                    tp_details = {
                        "symbol": pos.symbol, "qty": pos.qty, "pos_type": pos_type,
                        "price": current_price, "change_pct": round(change_pct, 2),
                    }
                    tp_closed = self.analytics.plan_closed_lots_for_symbol(
                        symbol=pos.symbol,
                        direction=pos_type,
                        close_qty=float(abs(pos.qty)),
                    )
                    if tp_closed:
                        tp_details["closed_lots"] = tp_closed
                    if entry_name:
                        tp_details["strategy_name"] = entry_name
                        tp_details["entry_strategy_name"] = entry_name
                    if entry_type:
                        tp_details["strategy_type"] = entry_type
                    self.audit.log("TAKE_PROFIT_TRIGGERED", "position", pos.position_id, tp_details)
                    self.analytics.record(
                        "TAKE_PROFIT_TRIGGERED",
                        symbol=pos.symbol,
                        strategy_name=entry_name,
                        strategy_type=entry_type,
                        side="SELL" if pos_type == "long" else "BUY",
                        qty=abs(pos.qty),
                        price=current_price,
                        change_pct=round(change_pct, 2),
                        trading_mode=self.trading_mode,
                        idempotency_key=TradeAnalyticsService.exit_idempotency_key(
                            "TAKE_PROFIT_TRIGGERED", str(pos.position_id),
                        ),
                        details=tp_details,
                    )
                    entry_attribution.clear_entry(pos.symbol)
                    self.notification.notify(
                        NotificationEvent.TAKE_PROFIT_TRIGGERED,
                        f"Take profit [{pos_type}]: {pos.symbol} {abs(pos.qty)}株 @ {current_price} (+{round(change_pct, 2)}%)",
                        {"symbol": pos.symbol, "qty": abs(pos.qty), "pos_type": pos_type, "price": current_price},
                    )

        daily_pl = self._compute_daily_realized_pl()
        max_daily_loss = bot_setting.max_daily_loss if bot_setting else Decimal("0")
        emergency = self.bot_setting_repo.get_latest().emergency_stop_active

        msg = "No SL/TP hits."
        if stop_loss_hits:
            msg = f"Stop loss triggered for: {[h['symbol'] for h in stop_loss_hits]}"
        if take_profit_hits:
            msg = f"Take profit triggered for: {[h['symbol'] for h in take_profit_hits]}"

        return RiskCheckResult(
            passed=len(stop_loss_hits) == 0,
            message=msg,
            stop_loss_hits=stop_loss_hits,
            take_profit_hits=take_profit_hits,
            daily_realized_pl=daily_pl,
            max_daily_loss=max_daily_loss,
            emergency_stop_active=emergency,
        )

    # ------------------------------------------------------------------
    # private helpers
    # ------------------------------------------------------------------

    def _check_position_limit(self, symbol: str) -> Optional[RiskCheckResult]:
        """ポジション数上限をチェックする。

        新規銘柄のエントリー時に、同時保有ポジション数（買い・空売りとも）が
        上限に達していないか確認する。既存ポジションがある銘柄への追加注文はカウントしない。

        Args:
            symbol: 発注対象銘柄。

        Returns:
            チェック失敗時は RiskCheckResult、問題なければ None。
        """
        bot_setting = self.bot_setting_repo.get_latest()
        max_positions = bot_setting.max_positions if bot_setting else 0
        if max_positions <= 0:
            return None

        broker_positions = self._fetch_broker_positions()  # moomoo 直参照
        existing = next((p for p in broker_positions if p.symbol == symbol), None)
        if existing is not None:
            return None  # 既存ポジション（買い・空売りとも）への追加は制限しない

        current_count = len(broker_positions)
        if current_count >= max_positions:
            return RiskCheckResult(
                passed=False,
                message=f"Position limit reached: {current_count}/{max_positions}",
                emergency_stop_active=False,
            )
        return None

    def _check_capital_allocation(
        self, symbol: str, investment_amount: Decimal
    ) -> Optional[RiskCheckResult]:
        """資金配分上限をチェックする。

        1銘柄への投資額が総資産に対する割合上限を超えていないか確認する。

        Args:
            symbol: 発注対象銘柄。
            investment_amount: 想定投資額。

        Returns:
            チェック失敗時は RiskCheckResult、問題なければ None。
        """
        bot_setting = self.bot_setting_repo.get_latest()
        max_pct = bot_setting.max_capital_per_symbol_pct if bot_setting else Decimal("0")
        if max_pct <= 0 or investment_amount <= 0:
            return None

        total_asset = self._budget_capital_base()
        if total_asset <= 0:
            return None

        alloc_pct = investment_amount / total_asset * 100
        if Decimal(str(alloc_pct)) > max_pct:
            return RiskCheckResult(
                passed=False,
                message=(
                    f"Capital allocation exceeded for {symbol}: "
                    f"{round(float(alloc_pct), 1)}% > {max_pct}%"
                ),
                emergency_stop_active=False,
            )
        return None

    def _budget_capital_base(self) -> Decimal:
        """資金配分・上限計算用の基準元本（USD）。moomoo 口座通貨とは独立。"""
        bot_setting = self.bot_setting_repo.get_latest()
        base = bot_setting.base_capital if bot_setting else Decimal("0")
        return base if base > 0 else Decimal("0")

    def _check_no_pyramiding(self, symbol: str, side: str) -> Optional[RiskCheckResult]:
        """同一銘柄への追加買い（ナンピン）を禁止する。"""
        if side != "BUY" or not symbol:
            return None
        for pos in self._fetch_broker_positions():
            if pos.symbol != symbol:
                continue
            if pos.qty > 0:
                return RiskCheckResult(
                    passed=False,
                    message=f"追加買い禁止: {symbol} に既存ロング {pos.qty} 株",
                    emergency_stop_active=False,
                )
            break
        pending_buy = 0.0
        for row in self._fetch_open_orders():
            if str(row.get("code", "")) != symbol:
                continue
            if str(row.get("trd_side", "")).upper() == "BUY":
                pending_buy += float(row.get("qty", 0) or 0)
        if pending_buy > 0:
            return RiskCheckResult(
                passed=False,
                message=f"追加買い禁止: {symbol} に未約定の買い {pending_buy} 株",
                emergency_stop_active=False,
            )
        return None

    def _estimate_total_asset(self) -> Decimal:
        """moomoo 口座情報の total_assets をそのまま返す。

        moomoo の accinfo_query（refresh_cache=True）を正とし、
        手動計算（現金＋時価総額）は行わない。

        Returns:
            moomoo が算出した総資産額。
        """
        if self.runtime_snapshot is not None and self.runtime_snapshot.total_assets is not None:
            return self.runtime_snapshot.total_assets
        try:
            account = self.broker.get_account_information()
            if account.status == "ok" and account.funds:
                return Decimal(str(account.funds[0].get("total_assets", 0)))
        except Exception:
            pass
        return Decimal("0")

    def _compute_daily_realized_pl(self) -> Decimal:
        """本取引日の実現損益を moomoo 履歴から算出する。"""
        return PnlService(self.db, self.settings)._compute_realized_pl()

    def _fetch_open_orders(self) -> list[dict]:
        """moomoo から未決済注文行を取得する。"""
        resp = self.broker.get_orders(history=False)
        if resp.status != "ok":
            return []
        return filter_open_orders(resp.orders)

    def _close_side_for_position(self, pos: SimpleNamespace) -> str:
        return "SELL" if pos.qty > 0 else "BUY"

    def _has_pending_close(self, symbol: str) -> bool:
        """指定銘柄に未決済の決済方向注文があるか。"""
        pos = next((p for p in self._fetch_broker_positions() if p.symbol == symbol), None)
        if pos is None:
            return False
        close_side = self._close_side_for_position(pos)
        for row in self._fetch_open_orders():
            if str(row.get("code", "")) != symbol:
                continue
            if str(row.get("trd_side", "")).upper() == close_side:
                return True
        return False

    def _has_recent_rejected_close(self, symbol: str) -> bool:
        """直近の REJECTED 決済クールダウン中か。"""
        rejected_at = self._rejected_close_at.get(symbol)
        if rejected_at is None:
            return False
        cutoff = datetime.now(timezone.utc) - timedelta(seconds=RISK_REJECTED_COOLDOWN_SEC)
        return rejected_at >= cutoff

    def _create_close_order(
        self, pos: SimpleNamespace, current_price: float, label: str = "Risk Close",
    ) -> CloseOrderResult:
        """ポジション決済注文を moomoo 経由で発行する。"""
        if pos.qty > 0:
            side = "SELL"
            qty = abs(pos.qty)
        else:
            side = "BUY"
            qty = abs(pos.qty)

        order_type, limit_price, session, unsupported_eth = self.mode_policy.resolve_close_order_params(current_price)
        if unsupported_eth:
            self._rejected_close_at[pos.symbol] = datetime.now(timezone.utc)
            return CloseOrderResult(
                symbol=pos.symbol,
                status="REJECTED",
                message="Broker rejected: paper account does not support ETH stop-loss/take-profit close.",
            )

        result = self.broker.place_order(
            symbol=pos.symbol,
            side=side,
            order_type=order_type,
            qty=qty,
            price=limit_price,
            session=session,
        )
        if result["status"] != "ok":
            self._rejected_close_at[pos.symbol] = datetime.now(timezone.utc)
            return CloseOrderResult(
                symbol=pos.symbol,
                status="REJECTED",
                message=f"Broker rejected: {result['message']}",
            )

        broker_order_id = result["broker_order_id"]
        from app.services.broker_order_helpers import sync_order_with_retry

        synced = sync_order_with_retry(self.broker, broker_order_id)
        status = synced.status if synced else "PENDING"
        message = "Risk management close."
        if synced:
            message = f"Broker status: {status}"

        entry = self._resolve_entry_attribution(pos.symbol)
        entry_name = entry.get("strategy_name") if entry else None
        entry_type = entry.get("strategy_type") if entry else None
        close_reason = "stop_loss" if "Stop Loss" in label else "take_profit"
        self.analytics.record_broker_order(
            symbol=pos.symbol,
            side=side,
            qty=qty,
            broker_order_id=broker_order_id,
            status=status,
            trading_mode=self.trading_mode,
            strategy_name=entry_name,
            strategy_type=entry_type,
            price=current_price,
            close_reason=close_reason,
        )

        return CloseOrderResult(
            symbol=pos.symbol,
            status=status,
            broker_order_id=broker_order_id,
            message=message,
        )

    def _recycle_pending_close_order(self, symbol: str, current_price: float) -> None:
        """セッション不整合や価格乖離のある未約定決済注文を取消する。"""
        pos = next((p for p in self._fetch_broker_positions() if p.symbol == symbol), None)
        if pos is None:
            return
        close_side = self._close_side_for_position(pos)
        pending_row = None
        for row in self._fetch_open_orders():
            if str(row.get("code", "")) != symbol:
                continue
            if str(row.get("trd_side", "")).upper() == close_side:
                pending_row = row
                break
        if pending_row is None:
            return

        desired_order_type, desired_limit_price, _session, unsupported_eth = (
            self.mode_policy.resolve_close_order_params(current_price)
        )
        if unsupported_eth:
            return

        existing_type = str(pending_row.get("order_type", "NORMAL"))
        should_replace = desired_order_type != existing_type
        if not should_replace and desired_order_type == "NORMAL" and current_price > 0:
            existing_limit = float(pending_row.get("price", 0) or 0)
            if existing_limit <= 0:
                should_replace = True
            else:
                diff_ratio = abs(existing_limit - current_price) / current_price
                should_replace = diff_ratio >= RISK_CLOSE_PRICE_DIFF_RATIO

        if not should_replace:
            return

        broker_order_id = str(pending_row.get("order_id", ""))
        if broker_order_id:
            cancel = self.broker.cancel_order(broker_order_id)
            if cancel.get("status") != "ok":
                return

