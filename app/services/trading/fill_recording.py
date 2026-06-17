"""約定同期・決済補完・建玉意図解決。TradingService から切り出した。"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import TYPE_CHECKING, Any, Optional

from app.schemas.order import OrderRequest, OrderResponse
from app.services.analytics.service import TradeAnalyticsService
from app.services.trading import entry_attribution
from app.services.trading.symbol_exposure_guard import SymbolExposureGuard

if TYPE_CHECKING:
    from app.services.trading.service import TradingService

logger = logging.getLogger(__name__)


class TradingFillRecorder:
    """分析ログへの約定記録と決済 fill 補完を担当する。"""

    def __init__(self, service: TradingService) -> None:
        self._service = service

    def repair_pending_close_fills(self, *, since: Optional[datetime] = None, limit: int = 100) -> int:
        """決済注文（終場・損切・利確）の未記録約定をブローカー照会で補完する。"""
        since = since or (datetime.now(timezone.utc) - timedelta(days=7))
        repaired = 0
        rows = self._service.analytics.repo.list_events(
            event_type="ORDER_CREATED",
            since=since,
            limit=limit,
        )
        for row in rows:
            details = row.details or {}
            if not details.get("close_reason"):
                continue
            if not row.broker_order_id:
                continue
            fill_key = TradeAnalyticsService.order_idempotency_key(
                "ORDER_FILLED", row.broker_order_id,
            )
            if self._service.analytics.repo.exists_by_idempotency_key(fill_key):
                continue
            synced = self._service._fetch_order_response(row.broker_order_id)
            if not synced or synced.status not in ("FILLED", "PARTIAL"):
                continue
            fill_price = float(synced.filled_price) if synced.filled_price else (
                float(row.price) if row.price is not None else None
            )
            order_at = row.created_at
            if order_at.tzinfo is None:
                order_at = order_at.replace(tzinfo=timezone.utc)
            self._service.analytics.record(
                "ORDER_FILLED",
                symbol=row.symbol,
                strategy_name=row.strategy_name,
                strategy_type=row.strategy_type,
                side=row.side,
                qty=synced.filled_qty or row.qty,
                price=fill_price,
                trading_mode=row.trading_mode,
                broker_order_id=row.broker_order_id,
                idempotency_key=fill_key,
                details={**details, "status": synced.status},
                created_at=order_at + timedelta(milliseconds=1),
            )
            repaired += 1
        return repaired

    def resolve_position_intent(self, request: OrderRequest, current_qty: float) -> str:
        """注文の建玉意図を解決する（明示指定 > DB未決済ロット > ブローカー建玉）。"""
        if request.position_intent:
            return request.position_intent
        guard = SymbolExposureGuard(self._service.analytics, self._service.broker)
        try:
            return guard.classify_intent_for_symbol(
                request.symbol,
                request.side,
                broker_qty=current_qty,
            ).value
        except Exception:
            logger.debug(
                "Intent resolution fell back to broker qty for %s",
                request.symbol,
                exc_info=True,
            )
            return guard.classify_intent(request.side, current_qty).value

    def record_synced_fill(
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
        """約定同期後の分析ログを建玉意図に沿って記録する。"""
        fill_price = float(synced.filled_price) if synced.filled_price else current_price
        fill_qty = float(synced.filled_qty or resolved_qty)
        fill_recorded_at = datetime.now(timezone.utc)

        if position_intent == "open_long" and request.strategy_name:
            entry_attribution.record_entry(
                request.symbol, request.strategy_name, request.strategy_type,
            )
        elif position_intent == "open_short" and request.strategy_name:
            entry_attribution.record_entry(
                request.symbol, request.strategy_name, request.strategy_type,
            )

        if position_intent in ("close_long", "cover_short") and request.strategy_name:
            close_direction = "long" if position_intent == "close_long" else "short"
            entry = entry_attribution.get_entry(request.symbol) or (
                self._service.analytics.lookup_entry_strategy(request.symbol)
            )
            entry_name = entry.get("strategy_name") if entry else request.strategy_name
            entry_type = entry.get("strategy_type") if entry else request.strategy_type
            closed_lots = self._service.analytics.plan_closed_lots_for_symbol(
                symbol=request.symbol,
                direction=close_direction,
                close_qty=fill_qty,
            )
            exit_details: dict[str, Any] = {
                "entry_strategy_name": entry_name,
                "exit_channel": "strategy_signal",
                "broker_order_id": broker_order_id,
                "position_intent": position_intent,
            }
            if position_intent == "cover_short":
                exit_details["position_side"] = "short"
            if closed_lots:
                exit_details["closed_lots"] = closed_lots
            exit_message = (
                "Strategy signal BUY (cover short)"
                if position_intent == "cover_short"
                else "Strategy signal SELL (close long)"
            )
            self._service.analytics.record(
                "STRATEGY_EXIT_TRIGGERED",
                symbol=request.symbol,
                strategy_name=entry_name,
                strategy_type=entry_type,
                side=request.side,
                qty=synced.filled_qty or resolved_qty,
                price=fill_price,
                trading_mode=self._service.trading_mode,
                broker_order_id=broker_order_id,
                message=exit_message,
                idempotency_key=TradeAnalyticsService.order_idempotency_key(
                    "STRATEGY_EXIT_TRIGGERED", broker_order_id,
                ),
                details=exit_details,
            )
            entry_attribution.clear_entry(request.symbol)

        is_entry_fill = position_intent in ("open_long", "open_short")
        fill_details: dict[str, Any] = {
            **order_details,
            "status": synced.status,
            "position_intent": position_intent,
            "is_entry": is_entry_fill,
        }
        if is_entry_fill:
            fill_details["position_lot_id"] = broker_order_id
            fill_details["position_direction"] = (
                "long" if position_intent == "open_long" else "short"
            )
        self._service.analytics.record(
            "ORDER_FILLED",
            symbol=request.symbol,
            strategy_name=request.strategy_name,
            strategy_type=request.strategy_type,
            signal=request.signal,
            side=request.side,
            qty=synced.filled_qty or resolved_qty,
            price=fill_price,
            trading_mode=self._service.trading_mode,
            broker_order_id=broker_order_id,
            idempotency_key=TradeAnalyticsService.order_idempotency_key("ORDER_FILLED", broker_order_id),
            details=fill_details,
            created_at=fill_recorded_at,
        )
