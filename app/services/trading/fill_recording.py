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
        """Args:
            service: 親 TradingService（broker / analytics 等へ委譲する）。
        """
        self._service = service

    def repair_pending_close_fills(self, *, since: Optional[datetime] = None, limit: int = 100) -> int:
        """決済注文（終場・損切・利確）の未記録約定をブローカー照会で補完する。

        ORDER_CREATED かつ close_reason 付きで ORDER_FILLED が未記録の行を走査し、
        ブローカー側が約定済みなら分析ログへ追記する。

        Args:
            since: 走査開始時刻（UTC）。未指定時は直近7日。
            limit: 取得する ORDER_CREATED イベントの上限件数。

        Returns:
            補完（新規 ORDER_FILLED 記録）した件数。
        """
        since = since or (datetime.now(timezone.utc) - timedelta(days=7))
        repaired = 0
        rows = self._service.analytics.repo.list_events(
            event_type="ORDER_CREATED",
            since=since,
            limit=limit,
        )
        for row in rows:
            details = row.details or {}
            # 決済系注文のみ対象（通常エントリーはスキップ）
            if not details.get("close_reason"):
                continue
            if not row.broker_order_id:
                continue
            fill_key = TradeAnalyticsService.order_idempotency_key(
                "ORDER_FILLED", row.broker_order_id,
            )
            # 既に約定記録済みなら二重登録しない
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
        """注文の建玉意図を解決する（明示指定 > DB未決済ロット > ブローカー建玉）。

        Args:
            request: 発注リクエスト（position_intent があれば最優先）。
            current_qty: ブローカー建玉数量（正=ロング、負=ショート）。

        Returns:
            建玉意図文字列（open_long / open_short / close_long / cover_short 等）。
        """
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
            # DB 参照失敗時はブローカー建玉数量のみで意図を推定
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
        """約定同期後の分析ログを建玉意図に沿って記録する。

        エントリー時は戦略紐付け、決済時は STRATEGY_EXIT_TRIGGERED と ORDER_FILLED を記録する。

        Args:
            request: 元の発注リクエスト。
            order_details: ORDER_CREATED 時に保存した詳細辞書。
            position_intent: 解決済み建玉意図。
            synced: ブローカー同期済み注文レスポンス。
            resolved_qty: 発注時に決定した数量。
            current_price: 発注時点の参考価格。
            broker_order_id: ブローカー注文 ID。
        """
        fill_price = float(synced.filled_price) if synced.filled_price else current_price
        fill_qty = float(synced.filled_qty or resolved_qty)
        fill_recorded_at = datetime.now(timezone.utc)

        # エントリー約定時: 戦略を銘柄に紐付け（ロング・ショート共通）
        if position_intent == "open_long" and request.strategy_name:
            entry_attribution.record_entry(
                request.symbol, request.strategy_name, request.strategy_type,
            )
        elif position_intent == "open_short" and request.strategy_name:
            entry_attribution.record_entry(
                request.symbol, request.strategy_name, request.strategy_type,
            )

        # 決済約定時: エントリー戦略を引き継いで EXIT イベントを記録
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
        # エントリー fill にはロット ID と方向を付与（未決済ロット追跡用）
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
