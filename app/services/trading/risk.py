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
from app.factories.broker_factory import BrokerFactory
from app.interfaces.broker_gateway import BrokerGateway
from app.repositories.bot_setting_repository import BotSettingRepository
from app.repositories.paper_position_repository import PaperPositionRepository
from app.repositories.system_setting_repository import SystemSettingRepository
from app.infrastructure.audit import AuditService
from app.services.trading import entry_attribution
from app.services.analytics.service import TradeAnalyticsService
from app.infrastructure.cache import setting_cache
from app.infrastructure.notification import NotificationEvent, NotificationService
from app.domain.trading_mode_policy import TradingModePolicy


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
        """RiskService を初期化する。

        Args:
            db: SQLAlchemy セッション。
            settings: アプリケーション設定。
            broker: 共有利用する BrokerGateway。未指定時は新規生成。
            runtime_snapshot: 同一サイクル内で共有するブローカーデータ。
        """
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
        from app.services.trading.risk_close_orders import RiskCloseOrders
        from app.services.trading.risk_order_guards import RiskOrderGuards
        from app.services.trading.risk_position_evaluator import PositionRiskEvaluator

        self._close_orders = RiskCloseOrders(self)
        self._order_guards = RiskOrderGuards(self)
        self._position_evaluator = PositionRiskEvaluator(self)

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
        """注文発行前のリスクチェック（RiskOrderGuards へ委譲）。"""
        return self._order_guards.check_before_order(symbol, investment_amount, side=side)

    def evaluate_positions(self) -> RiskCheckResult:
        """損切・利確評価（PositionRiskEvaluator へ委譲）。"""
        return self._position_evaluator.evaluate_positions()

    def _check_position_limit(self, symbol: str) -> Optional[RiskCheckResult]:
        return self._order_guards._check_position_limit(symbol)

    def _check_capital_allocation(self, symbol: str, investment_amount: Decimal) -> Optional[RiskCheckResult]:
        return self._order_guards._check_capital_allocation(symbol, investment_amount)

    def _budget_capital_base(self) -> Decimal:
        return self._order_guards._budget_capital_base()

    def _check_no_pyramiding(self, symbol: str, side: str) -> Optional[RiskCheckResult]:
        return self._order_guards._check_no_pyramiding(symbol, side)

    def _estimate_total_asset(self) -> Decimal:
        return self._order_guards._estimate_total_asset()

    def _compute_daily_realized_pl(self) -> Decimal:
        return self._order_guards._compute_daily_realized_pl()

    def _fetch_open_orders(self) -> list[dict]:
        return self._order_guards._fetch_open_orders()

    def _close_side_for_position(self, pos: SimpleNamespace) -> str:
        return self._close_orders._close_side_for_position(pos)

    def _has_pending_close(self, symbol: str) -> bool:
        return self._close_orders._has_pending_close(symbol)

    def _has_recent_rejected_close(self, symbol: str) -> bool:
        return self._close_orders._has_recent_rejected_close(symbol)

    def _create_close_order(self, pos: SimpleNamespace, current_price: float, label: str = "Risk Close") -> CloseOrderResult:
        return self._close_orders._create_close_order(pos, current_price, label=label)

    def _recycle_pending_close_order(self, symbol: str, current_price: float) -> None:
        self._close_orders._recycle_pending_close_order(symbol, current_price)
