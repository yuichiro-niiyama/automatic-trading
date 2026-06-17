"""paper/live 共通の取引オーケストレーションサービス。"""

from typing import Optional, Any

import logging
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

from sqlalchemy.orm import Session

from app.core.config import Settings
from app.factories.broker_factory import BrokerFactory
from app.interfaces.broker_gateway import BrokerGateway
from app.repositories.bot_setting_repository import BotSettingRepository
from app.repositories.paper_position_repository import PaperPositionRepository
from app.services.trading import entry_attribution
from app.repositories.system_setting_repository import SystemSettingRepository
from app.schemas.broker import BrokerExecutionsResponse
from app.schemas.order import CancelOrderResponse, OrderRequest, OrderResponse
from app.schemas.position import (
    PaperPositionSummaryResponse,
    PositionAutoTradeToggleResponse,
    PositionSyncItem,
    PositionSyncResponse,
)
from app.infrastructure.audit import AuditService
from app.services.trading.symbol_exposure_guard import EntryIntent, SymbolExposureGuard
from app.services.analytics.service import TradeAnalyticsService
from app.services.broker.order_helpers import (
    broker_row_to_response,
    filter_open_orders,
    is_open_order_status,
    map_moomoo_status,
    pending_qty_for_symbol,
    sync_order_with_retry,
)
from app.infrastructure.notification import NotificationEvent, NotificationService
from app.services.trading.fill_recording import TradingFillRecorder
from app.services.trading.order_sizing import parameters_from_order_request, resolve_order_qty_with_meta
from app.services.trading.order_validation import OrderValidationService
from app.services.trading.position_view import TradingPositionView
from app.services.trading.risk import EmergencyStopResult, RiskCheckResult, RiskService

logger = logging.getLogger(__name__)


class TradingService:
    """paper/live 共通の取引オーケストレーションサービス。

    注文・ポジション情報は moomoo SDK を正とし、DB には auto_trade フラグのみ保持する。
    """

    @dataclass
    class RuntimeTradingSnapshot:
        """同一サイクル内で共有する取引用スナップショット。"""

        price_by_symbol: Optional[dict[str, float]] = None
        available_cash: Optional[float] = None
        open_order_rows: Optional[list[dict]] = None

    def __init__(
        self,
        db: Session,
        settings: Settings,
        broker: Optional[BrokerGateway] = None,
        risk_service: Optional[RiskService] = None,
        runtime_snapshot: Optional[RuntimeTradingSnapshot] = None,
    ) -> None:
        """
        Args:
            db: SQLAlchemy セッション。
            settings: アプリケーション設定。
            broker: 共有利用する BrokerGateway。未指定時は新規生成。
            risk_service: 共有利用する RiskService。未指定時は新規生成。
            runtime_snapshot: 同一サイクル内で共有する broker データ。
        """
        self.db = db
        self.settings = settings
        system_setting = SystemSettingRepository(db).get_latest()
        self.broker = broker or BrokerFactory.create(settings, db_system=system_setting)
        self.trading_mode = self.broker.profile.trading_mode
        self.position_repo = PaperPositionRepository(db, trading_mode=self.trading_mode)
        self.validator = OrderValidationService()
        self.risk_service = risk_service or RiskService(db, settings, broker=self.broker)
        self.audit = AuditService(db)
        self.analytics = TradeAnalyticsService(db)
        self.notification = NotificationService()
        self.runtime_snapshot = runtime_snapshot
        self._fill_recorder = TradingFillRecorder(self)
        self._position_view = TradingPositionView(self)

    def place_order(self, request: OrderRequest) -> OrderResponse:
        """注文を受け付けて発行する（TradingOrderPlacement へ委譲）。"""
        if not hasattr(self, "_order_placement"):
            from app.services.trading.order_placement import TradingOrderPlacement
            self._order_placement = TradingOrderPlacement(self)
        return self._order_placement.place(request)

    def get_positions(self) -> PaperPositionSummaryResponse:
        """moomoo からポジションと口座情報を取得し、auto_trade フラグをマージする。"""
        return self._get_broker_positions()

    def get_orders(
        self,
        history: bool = False,
        start_date: Optional[date] = None,
        end_date: Optional[date] = None,
        open_only: bool = False,
    ) -> list[OrderResponse]:
        """moomoo から注文一覧を取得する。

        Args:
            history: true の場合は履歴注文を取得する。
            start_date: 履歴取得の開始日。
            end_date: 履歴取得の終了日。
            open_only: true の場合は未決済注文のみ返す。

        Returns:
            新しい順に並べた OrderResponse のリスト。
        """
        broker_resp = self.broker.get_orders(
            history=history,
            start_date=start_date.isoformat() if start_date else None,  # type: ignore[arg-type]
            end_date=end_date.isoformat() if end_date else None,  # type: ignore[arg-type]
        )
        if broker_resp.status != "ok":
            return []

        # broker 行を OrderResponse へ変換し、open_only 時は未決済のみ残す。
        results: list[OrderResponse] = []
        for bo in broker_resp.orders:
            resp = broker_row_to_response(bo)
            if resp is None:
                continue
            if open_only and not is_open_order_status(resp.status):
                continue
            results.append(resp)

        # created_at の降順で並べ替える。
        results.sort(
            key=lambda r: r.created_at or datetime.min.replace(tzinfo=timezone.utc),
            reverse=True,
        )
        return results

    def get_executions(
        self,
        history: bool = False,
        start_date: Optional[date] = None,
        end_date: Optional[date] = None,
    ) -> BrokerExecutionsResponse:
        """moomoo から約定一覧を取得する。"""
        return self.broker.get_executions(
            history=history,
            start_date=start_date.isoformat() if start_date else None,  # type: ignore[arg-type]
            end_date=end_date.isoformat() if end_date else None,  # type: ignore[arg-type]
        )

    def evaluate_pending_orders(self) -> list[OrderResponse]:
        """moomoo から未決済注文を再取得して返す。"""
        open_rows = self._fetch_open_order_rows(refresh=True)
        results: list[OrderResponse] = []
        for row in open_rows:
            resp = broker_row_to_response(row)
            if resp is not None:
                results.append(resp)
        return results

    def cancel_order(self, broker_order_id: str) -> CancelOrderResponse:
        """moomoo 上の注文をキャンセルする。"""
        # 最新ステータスを同期してからキャンセル可否を判定する。
        rows = self.broker.sync_order_status(broker_order_id=broker_order_id)
        if not rows or rows[0].get("status") == "error":
            raise ValueError(f"Order not found: {broker_order_id}")

        row = rows[0]
        symbol = str(row.get("code", ""))
        previous_status = map_moomoo_status(str(row.get("order_status", "")))
        # 終了済み注文はキャンセルせず現状を返す。
        if previous_status in ("CANCELED", "FILLED", "REJECTED"):
            return CancelOrderResponse(
                broker_order_id=broker_order_id,
                symbol=symbol,
                previous_status=previous_status,
                current_status=previous_status,
                message=f"Cannot cancel order in {previous_status} status.",
            )

        cancel = self.broker.cancel_order(broker_order_id)
        if cancel.get("status") != "ok":
            return CancelOrderResponse(
                broker_order_id=broker_order_id,
                symbol=symbol,
                previous_status=previous_status,
                current_status=previous_status,
                message=f"Cancel failed: {cancel.get('message', 'unknown')}",
            )

        synced = self._fetch_order_response(broker_order_id)
        current_status = synced.status if synced else "CANCELED"
        self.audit.log("ORDER_CANCELED", "order", broker_order_id, {
            "symbol": symbol,
            "previous_status": previous_status,
            "broker_order_id": broker_order_id,
        })
        self.notification.notify(
            NotificationEvent.ORDER_PENDING,
            f"Order {symbol} canceled.",
            {"broker_order_id": broker_order_id, "symbol": symbol},
        )
        return CancelOrderResponse(
            broker_order_id=broker_order_id,
            symbol=symbol,
            previous_status=previous_status,
            current_status=current_status,
            message="Order canceled.",
        )

    def close_all_positions(self, reason: str = "session_close") -> dict:
        """全保有ポジションを成行決済する（TradingSessionClose へ委譲）。"""
        if not hasattr(self, "_session_close"):
            from app.services.trading.session_close import TradingSessionClose
            self._session_close = TradingSessionClose(self)
        return self._session_close.close_all(reason=reason)

    def check_risk(self) -> RiskCheckResult:
        """損切・利確を評価する。"""
        return self.risk_service.evaluate_positions()

    def activate_emergency_stop(self, reason: str = "manual") -> EmergencyStopResult:
        """緊急停止を有効化する。"""
        return self.risk_service.activate_emergency_stop(reason)

    def deactivate_emergency_stop(self) -> EmergencyStopResult:
        """緊急停止を解除する。"""
        return self.risk_service.deactivate_emergency_stop()

    def sync_positions(self) -> PositionSyncResponse:
        """broker 銘柄に対応する auto_trade フラグ行を確保する。"""
        broker_resp = self.broker.get_positions()
        if broker_resp.status != "ok":
            return PositionSyncResponse(
                status="error",
                message=f"Broker position fetch failed: {broker_resp.message}",
            )

        added: list[PositionSyncItem] = []
        # broker 建玉がある銘柄の auto_trade 行を不足分だけ追加する。
        for bp in broker_resp.positions:
            symbol = str(bp.get("code", ""))
            qty = float(bp.get("qty", 0) or 0)
            if not symbol or qty == 0:
                continue
            existing = self.position_repo.get_by_symbol(symbol)
            if existing is None:
                self.position_repo.ensure_symbol(symbol)
                added.append(PositionSyncItem(symbol=symbol, action="added", new_qty=qty))

        return PositionSyncResponse(
            status="ok",
            added=added,
            updated=[],
            removed=[],
            message=f"Ensured auto-trade flags for {len(added)} symbols.",
        )

    def set_position_auto_trade(self, symbol: str, enabled: bool) -> PositionAutoTradeToggleResponse:
        """指定銘柄の自動売買対象フラグを更新する。"""
        normalized_symbol = (symbol or "").strip().upper()
        updated = self.position_repo.set_auto_trade_enabled(symbol=normalized_symbol, enabled=enabled)
        return PositionAutoTradeToggleResponse(
            symbol=updated.symbol,
            auto_trade_enabled=updated.auto_trade_enabled,
            message="Position auto-trade setting updated.",
        )

    def _fetch_open_order_rows(self, refresh: bool = False) -> list[dict]:
        # 同一サイクル内では runtime_snapshot のキャッシュを優先する。
        if not refresh and self.runtime_snapshot and self.runtime_snapshot.open_order_rows is not None:
            return self.runtime_snapshot.open_order_rows

        broker_resp = self.broker.get_orders(history=False)
        if broker_resp.status != "ok":
            return []
        open_rows = filter_open_orders(broker_resp.orders)
        if self.runtime_snapshot is not None:
            self.runtime_snapshot.open_order_rows = open_rows
        return open_rows

    def _fetch_order_response(self, broker_order_id: str) -> Optional[OrderResponse]:
        rows = self.broker.sync_order_status(broker_order_id=broker_order_id)
        if not rows or rows[0].get("status") == "error":
            return None
        return broker_row_to_response(rows[0])

    def repair_pending_close_fills(self, *, since: Optional[datetime] = None, limit: int = 100) -> int:
        """決済注文の未記録約定補完（TradingFillRecorder へ委譲）。"""
        if not hasattr(self, "_fill_recorder"):
            self._fill_recorder = TradingFillRecorder(self)
        return self._fill_recorder.repair_pending_close_fills(since=since, limit=limit)

    def _resolve_position_intent(self, request: OrderRequest, current_qty: float) -> str:
        """注文の建玉意図を解決する（TradingFillRecorder へ委譲）。"""
        if not hasattr(self, "_fill_recorder"):
            self._fill_recorder = TradingFillRecorder(self)
        return self._fill_recorder.resolve_position_intent(request, current_qty)

    def _record_synced_fill(
        self,
        *,
        request: OrderRequest,
        order_details: dict[str, Any],
        position_intent: str,
        synced: OrderResponse,
        resolved_qty: float,
        current_price: float,
        broker_order_id: str,
    ) -> None:
        """約定同期後の分析ログ記録（TradingFillRecorder へ委譲）。"""
        if not hasattr(self, "_fill_recorder"):
            self._fill_recorder = TradingFillRecorder(self)
        self._fill_recorder.record_synced_fill(
            request=request,
            order_details=order_details,
            position_intent=position_intent,
            synced=synced,
            resolved_qty=resolved_qty,
            current_price=current_price,
            broker_order_id=broker_order_id,
        )

    def _fetch_position_qty(self, symbol: str) -> float:
        """銘柄のブローカー建玉数量（TradingPositionView へ委譲）。"""
        if not hasattr(self, "_position_view"):
            self._position_view = TradingPositionView(self)
        return self._position_view.fetch_position_qty(symbol)

    def _get_broker_positions(self) -> PaperPositionSummaryResponse:
        """ブローカー建玉一覧（TradingPositionView へ委譲）。"""
        if not hasattr(self, "_position_view"):
            self._position_view = TradingPositionView(self)
        return self._position_view.get_broker_positions()

    def _fetch_prices(self, symbol: str) -> tuple[float, Optional[float], Optional[float]]:
        """銘柄の現在価格（TradingPositionView へ委譲）。"""
        if not hasattr(self, "_position_view"):
            self._position_view = TradingPositionView(self)
        return self._position_view.fetch_prices(symbol)

    def _fetch_available_cash_usd(self) -> float:
        """USD 口座残高（TradingPositionView へ委譲）。"""
        if not hasattr(self, "_position_view"):
            self._position_view = TradingPositionView(self)
        return self._position_view.fetch_available_cash_usd()

    def _resolve_sizing(
        self,
        request: OrderRequest,
        current_price: float,
    ) -> tuple[float, Optional[str], Optional[float]]:
        """リクエストから発注株数を決定する。"""
        bot_setting = BotSettingRepository(self.db).get_latest()
        params = parameters_from_order_request(
            qty=request.qty,
            order_notional_usd=request.order_notional_usd,
            use_symbol_budget=request.use_symbol_budget,
        )
        return resolve_order_qty_with_meta(
            params,
            price_usd=current_price,
            bot_setting=bot_setting,
        )

    def _record_order_rejected(
        self,
        request: OrderRequest,
        message: str,
        *,
        qty: Optional[float] = None,
    ) -> None:
        """拒否注文を分析ログに記録する。"""
        # 同一分・同一銘柄の重複拒否ログを抑止するためのキー。
        minute_key = datetime.now(timezone.utc).strftime("%Y%m%d%H%M")
        reject_key = (
            f"ORDER_REJECTED:{request.symbol}:{request.side}:{minute_key}:"
            f"{request.strategy_name or ''}:{message[:80]}"
        )
        self.analytics.record(
            "ORDER_REJECTED",
            symbol=request.symbol,
            strategy_name=request.strategy_name,
            strategy_type=request.strategy_type,
            signal=request.signal,
            side=request.side,
            qty=qty if qty is not None else request.qty,
            trading_mode=self.trading_mode,
            idempotency_key=reject_key,
            message=message,
        )

    @staticmethod
    def _build_rejected_response(
        request: OrderRequest,
        message: str,
        *,
        qty: float = 0,
        sizing_method: Optional[str] = None,
        order_notional_usd: Optional[float] = None,
    ) -> OrderResponse:
        return OrderResponse(
            symbol=request.symbol,
            side=request.side,
            order_type=request.order_type,
            qty=qty,
            limit_price=Decimal(str(request.limit_price)) if request.limit_price else None,
            broker_order_id=None,
            filled_qty=0,
            filled_price=None,
            status="REJECTED",
            message=message,
            confirmation_required=False,
            sizing_method=sizing_method,  # type: ignore[arg-type]
            order_notional_usd=order_notional_usd,
            created_at=datetime.now(timezone.utc),
            updated_at=datetime.now(timezone.utc),
        )


# 後方互換
PaperTradingService = TradingService
