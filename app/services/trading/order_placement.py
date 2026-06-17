"""注文発行オーケストレーション。TradingService から切り出した。"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from decimal import Decimal
from typing import TYPE_CHECKING

from app.repositories.bot_setting_repository import BotSettingRepository
from app.schemas.order import OrderRequest, OrderResponse
from app.services.analytics.service import TradeAnalyticsService
from app.services.trading import entry_attribution
from app.services.trading.symbol_exposure_guard import SymbolExposureGuard
from app.services.broker.order_helpers import pending_qty_for_symbol
from app.infrastructure.notification import NotificationEvent

if TYPE_CHECKING:
    from app.services.trading.service import TradingService

logger = logging.getLogger(__name__)


class TradingOrderPlacement:
    """注文のバリデーション・リスクチェック・ブローカー発注を一連で実行する。"""

    def __init__(self, service: "TradingService") -> None:
        """Args:
            service: 親 TradingService。
        """
        self._svc = service

    def place(self, request: OrderRequest) -> OrderResponse:
        """注文を受け付け、バリデーション → リスクチェック → moomoo 発注を実行する。

        Args:
            request: 発注リクエスト。

        Returns:
            ブローカー応答または拒否理由を含む OrderResponse。
        """
        current_price, _, _ = self._svc._fetch_prices(request.symbol)
        if current_price <= 0:
            return self._svc._build_rejected_response(request, "Failed to fetch current price.", qty=0)

        resolved_qty, sizing_method, notional_usd = self._svc._resolve_sizing(
            request, current_price,
        )
        if resolved_qty <= 0:
            return self._svc._build_rejected_response(
                request,
                "注文数量を決定できません（金額が小さすぎる、または株価取得失敗）。",
                qty=0,
                sizing_method=sizing_method,
                order_notional_usd=notional_usd,
            )

        # live モードは明示確認なしでは発注しない
        if self._svc.trading_mode == "live" and not request.confirmed:
            return OrderResponse(
                symbol=request.symbol,
                side=request.side,
                order_type=request.order_type,
                qty=resolved_qty,
                limit_price=Decimal(str(request.limit_price)) if request.limit_price else None,
                status="CONFIRMATION_REQUIRED",
                message="Live mode requires order confirmation. Set confirmed=true to proceed.",
                confirmation_required=True,
                sizing_method=sizing_method,
                order_notional_usd=notional_usd,
            )

        available_cash = self._svc._fetch_available_cash_usd()

        investment_amount = Decimal(str(current_price)) * Decimal(str(resolved_qty))
        risk = self._svc.risk_service.check_before_order(
            request.symbol, investment_amount, side=request.side,
        )
        if not risk.passed:
            self._svc._record_order_rejected(request, risk.message, qty=resolved_qty)
            self._svc.notification.notify(
                NotificationEvent.ORDER_REJECTED,
                f"{request.symbol} {request.side} rejected: {risk.message}",
                {"symbol": request.symbol, "side": request.side, "qty": resolved_qty, "reason": risk.message},
            )
            return self._svc._build_rejected_response(
                request, risk.message, qty=resolved_qty,
                sizing_method=sizing_method,
                order_notional_usd=notional_usd,
            )

        current_qty = self._svc._fetch_position_qty(request.symbol)
        open_rows = self._svc._fetch_open_order_rows()
        pending_qty = pending_qty_for_symbol(open_rows, request.symbol, request.side)
        position_intent = self._svc._resolve_position_intent(request, current_qty)

        # 新規建玉のみ二重エントリーガードを適用（決済注文は対象外）
        dup_reason = None
        try:
            guard = SymbolExposureGuard(self._svc.analytics, self._svc.broker)
            if position_intent in ("open_long", "open_short"):
                dup_reason = guard.block_reason_for_new_entry(
                    request.symbol,
                    request.side,
                    open_order_rows=open_rows,
                )
        except Exception:
            logger.debug(
                "Exposure guard skipped for %s",
                request.symbol,
                exc_info=True,
            )
        if dup_reason:
            logger.info(
                "Reject duplicate entry: %s %s — %s",
                request.symbol, request.side, dup_reason,
            )
            return self._svc._build_rejected_response(
                request, dup_reason, qty=resolved_qty,
                sizing_method=sizing_method,
                order_notional_usd=notional_usd,
            )

        bot_setting = BotSettingRepository(self._svc.db).get_latest()
        budget_capital = float(bot_setting.base_capital) if bot_setting and bot_setting.base_capital > 0 else None
        max_capital_pct = (
            float(bot_setting.max_capital_per_symbol_pct)
            if bot_setting and bot_setting.max_capital_per_symbol_pct > 0
            else None
        )
        validation = self._svc.validator.validate(
            symbol=request.symbol,
            side=request.side,
            qty=float(resolved_qty),
            price=current_price,
            available_cash=available_cash,
            current_position_qty=current_qty,
            existing_pending_qty=pending_qty,
            budget_capital=budget_capital,
            max_capital_per_symbol_pct=max_capital_pct,
        )
        if not validation.valid:
            self._svc._record_order_rejected(request, validation.message, qty=resolved_qty)
            self._svc.notification.notify(
                NotificationEvent.ORDER_REJECTED,
                f"{request.symbol} {request.side} validation failed: {validation.message}",
                {"symbol": request.symbol, "side": request.side, "qty": resolved_qty, "reason": validation.message},
            )
            return self._svc._build_rejected_response(
                request, validation.message, qty=resolved_qty,
                sizing_method=sizing_method,
                order_notional_usd=notional_usd,
            )

        limit_price = float(request.limit_price) if request.limit_price else None
        result = self._svc.broker.place_order(
            symbol=request.symbol,
            side=request.side,
            order_type=request.order_type,
            qty=float(resolved_qty),
            price=limit_price,
            session=request.session,
        )

        if result["status"] != "ok":
            return self._svc._build_rejected_response(
                request, f"Broker rejected: {result['message']}", qty=resolved_qty,
                sizing_method=sizing_method,
                order_notional_usd=notional_usd,
            )

        broker_order_id = result["broker_order_id"]
        order_details = {
            "symbol": request.symbol,
            "side": request.side,
            "order_type": request.order_type,
            "qty": float(resolved_qty),
            "sizing_method": sizing_method,
            "order_notional_usd": notional_usd,
            "broker_order_id": broker_order_id,
            "trading_mode": self._svc.trading_mode,
            "strategy_name": request.strategy_name,
            "strategy_type": request.strategy_type,
            "signal": request.signal,
            "position_intent": position_intent,
        }
        self._svc.audit.log("ORDER_CREATED", "order", broker_order_id, order_details)
        # 注文受付時点でエントリー戦略を先行紐付け（即時約定前の参照用）
        if position_intent == "open_long" and request.strategy_name:
            entry_attribution.record_entry(
                request.symbol, request.strategy_name, request.strategy_type,
            )
        elif position_intent == "open_short" and request.strategy_name:
            entry_attribution.record_entry(
                request.symbol, request.strategy_name, request.strategy_type,
            )
        self._svc.analytics.record(
            "ORDER_CREATED",
            symbol=request.symbol,
            strategy_name=request.strategy_name,
            strategy_type=request.strategy_type,
            signal=request.signal,
            side=request.side,
            qty=resolved_qty,
            price=current_price,
            trading_mode=self._svc.trading_mode,
            broker_order_id=broker_order_id,
            idempotency_key=TradeAnalyticsService.order_idempotency_key("ORDER_CREATED", broker_order_id),
            details=order_details,
        )

        # 即時約定なら fill 記録まで一括処理
        synced = self._svc._fetch_order_response(broker_order_id)
        if synced is not None:
            if synced.status in ("FILLED", "PARTIAL"):
                self._svc._record_synced_fill(
                    request=request,
                    order_details=order_details,
                    position_intent=position_intent,
                    synced=synced,
                    resolved_qty=resolved_qty,
                    current_price=current_price,
                    broker_order_id=broker_order_id,
                )
            return synced

        return OrderResponse(
            broker_order_id=broker_order_id,
            symbol=request.symbol,
            side=request.side,
            order_type=request.order_type,
            qty=resolved_qty,
            limit_price=Decimal(str(limit_price)) if limit_price else None,
            status="PENDING",
            sizing_method=sizing_method,
            order_notional_usd=notional_usd,
            message="Order sent to broker.",
            created_at=datetime.now(timezone.utc),
            updated_at=datetime.now(timezone.utc),
        )
