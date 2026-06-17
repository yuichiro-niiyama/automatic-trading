"""取引分析イベントの記録。TradeAnalyticsService から切り出した。"""

import logging
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import TYPE_CHECKING, Any, Optional, Union

from app.models.trade_analytics_event import TradeAnalyticsEvent

if TYPE_CHECKING:
    from app.services.analytics.service import TradeAnalyticsService

logger = logging.getLogger(__name__)


class TradeAnalyticsEventRecorder:
    """分析イベントの DB 記録と冪等性キー生成を担当する。"""

    def __init__(self, owner: "TradeAnalyticsService") -> None:
        """Args:
            owner: 分析サービスファサード（repo / ロット計画へのアクセス用）。

        Returns:
            None。
        """
        self._owner = owner

    def record(
        self,
        event_type: str,
        *,
        symbol: Optional[str] = None,
        strategy_name: Optional[str] = None,
        strategy_type: Optional[str] = None,
        signal: Optional[str] = None,
        side: Optional[str] = None,
        qty: Union[float, Decimal, None] = None,
        price: Union[float, Decimal, None] = None,
        change_pct: Union[float, Decimal, None] = None,
        score: Union[float, Decimal, None] = None,
        trading_mode: Optional[str] = None,
        broker_order_id: Optional[str] = None,
        idempotency_key: Optional[str] = None,
        message: Optional[str] = None,
        details: Optional[dict[str, Any]] = None,
        created_at: Optional[datetime] = None,
    ) -> Optional[TradeAnalyticsEvent]:
        """分析イベントを1件記録する。idempotency_key 重複時はスキップ。失敗時は None。

        Args:
            event_type: イベント種別（ORDER_FILLED 等）。
            symbol: 銘柄コード。
            strategy_name: 戦略名。
            strategy_type: 戦略種別。
            signal: シグナル種別。
            side: BUY / SELL。
            qty: 数量。
            price: 価格。
            change_pct: 変化率。
            score: スコア。
            trading_mode: paper / live。
            broker_order_id: ブローカー注文 ID。
            idempotency_key: 重複防止キー。
            message: 表示メッセージ。
            details: 追加 JSON。
            created_at: 記録時刻（省略時は DB デフォルト）。

        Returns:
            作成された TradeAnalyticsEvent。重複・失敗時は None。
        """
        try:
            # 同一 idempotency_key の二重記録を防ぐ
            if idempotency_key and self._owner.repo.exists_by_idempotency_key(idempotency_key):
                return None
            entry = TradeAnalyticsEvent(
                event_type=event_type,
                symbol=symbol,
                strategy_name=strategy_name,
                strategy_type=strategy_type,
                signal=signal,
                side=side,
                qty=Decimal(str(qty)) if qty is not None else None,
                price=Decimal(str(price)) if price is not None else None,
                change_pct=Decimal(str(change_pct)) if change_pct is not None else None,
                score=Decimal(str(score)) if score is not None else None,
                trading_mode=trading_mode,
                broker_order_id=broker_order_id,
                idempotency_key=idempotency_key,
                message=message,
                details=details,
            )
            if created_at is not None:
                entry.created_at = created_at
            self._owner.repo.create(entry)
            return entry
        except Exception:
            logger.exception("Failed to record trade analytics event: %s %s", event_type, symbol)
            return None

    @staticmethod
    def signal_idempotency_key(
        signal: str,
        symbol: str,
        strategy_name: str,
        minute_key: str,
    ) -> str:
        """同一分・同一銘柄・同一戦略のシグナル重複を防ぐキー。

        Args:
            signal: SIGNAL_BUY 等。
            symbol: 銘柄コード。
            strategy_name: 戦略名。
            minute_key: 分単位の時刻キー。

        Returns:
            idempotency_key 文字列。
        """
        return f"SIGNAL:{signal}:{symbol}:{strategy_name}:{minute_key}"

    @staticmethod
    def order_idempotency_key(event_type: str, broker_order_id: str) -> str:
        """注文イベントの重複を防ぐキー。

        Args:
            event_type: ORDER_CREATED / ORDER_FILLED 等。
            broker_order_id: ブローカー注文 ID。

        Returns:
            idempotency_key 文字列。
        """
        return f"{event_type}:{broker_order_id}"

    @staticmethod
    def exit_idempotency_key(event_type: str, position_id: str) -> str:
        """損切・利確の重複記録を防ぐキー。

        Args:
            event_type: STOP_LOSS_TRIGGERED 等。
            position_id: ポジション識別子。

        Returns:
            idempotency_key 文字列。
        """
        return f"{event_type}:{position_id}"

    @staticmethod
    def session_close_idempotency_key(broker_order_id: str) -> str:
        """終場決済の重複記録を防ぐキー。

        Args:
            broker_order_id: ブローカー注文 ID。

        Returns:
            idempotency_key 文字列。
        """
        return f"SESSION_CLOSE_TRIGGERED:{broker_order_id}"

    def record_broker_order(
        self,
        *,
        symbol: str,
        side: str,
        qty: Union[float, Decimal],
        broker_order_id: str,
        status: str,
        trading_mode: Optional[str],
        strategy_name: Optional[str] = None,
        strategy_type: Optional[str] = None,
        price: Union[float, Decimal, None] = None,
        close_reason: Optional[str] = None,
        created_at: Optional[datetime] = None,
    ) -> None:
        """ブローカー直発注（リスク決済・終場決済等）の注文イベントを記録する。

        Args:
            symbol: 銘柄コード。
            side: BUY / SELL。
            qty: 数量。
            broker_order_id: ブローカー注文 ID。
            status: 注文ステータス（FILLED 等）。
            trading_mode: paper / live。
            strategy_name: エントリー戦略名。
            strategy_type: 戦略種別。
            price: 約定価格。
            close_reason: 決済理由（終場・損切等）。
            created_at: 記録時刻。
        """
        details: dict[str, Any] = {
            "broker_order_id": broker_order_id,
            "status": status,
        }
        if close_reason:
            details["close_reason"] = close_reason
        # ORDER_CREATED を先に記録（idempotency_key で重複防止）
        self.record(
            "ORDER_CREATED",
            symbol=symbol,
            strategy_name=strategy_name,
            strategy_type=strategy_type,
            side=side,
            qty=qty,
            price=price,
            trading_mode=trading_mode,
            broker_order_id=broker_order_id,
            idempotency_key=self.order_idempotency_key("ORDER_CREATED", broker_order_id),
            details=details,
            created_at=created_at,
        )
        # 約定済みなら ORDER_FILLED も記録（CREATED より 1ms 後）
        if status in ("FILLED", "PARTIAL"):
            fill_at = created_at
            if fill_at is not None:
                if fill_at.tzinfo is None:
                    fill_at = fill_at.replace(tzinfo=timezone.utc)
                fill_at = fill_at + timedelta(milliseconds=1)
            self.record(
                "ORDER_FILLED",
                symbol=symbol,
                strategy_name=strategy_name,
                strategy_type=strategy_type,
                side=side,
                qty=qty,
                price=price,
                trading_mode=trading_mode,
                broker_order_id=broker_order_id,
                idempotency_key=self.order_idempotency_key("ORDER_FILLED", broker_order_id),
                details=details,
                created_at=fill_at,
            )

    def record_session_close(
        self,
        *,
        symbol: str,
        side: str,
        qty: Union[float, Decimal],
        broker_order_id: str,
        status: str,
        trading_mode: Optional[str],
        reason: str,
        strategy_name: Optional[str] = None,
        strategy_type: Optional[str] = None,
        price: Union[float, Decimal, None] = None,
        created_at: Optional[datetime] = None,
    ) -> None:
        """終場前の自動決済を分析イベントとして記録する（エントリー戦略に帰属）。

        Args:
            symbol: 銘柄コード。
            side: 決済方向（ロング決済=SELL）。
            qty: 数量。
            broker_order_id: ブローカー注文 ID。
            status: 注文ステータス。
            trading_mode: paper / live。
            reason: 終場決済理由。
            strategy_name: エントリー戦略名。
            strategy_type: 戦略種別。
            price: 約定価格。
            created_at: 記録時刻。
        """
        base_at = created_at or datetime.now(timezone.utc)
        if base_at.tzinfo is None:
            base_at = base_at.replace(tzinfo=timezone.utc)
        close_direction = "long" if (side or "").upper() == "SELL" else "short"
        # 閉じる建玉ロットを事前計算して closed_lots に保存
        closed_lots = self._owner._lot_planner.plan_closed_lots_for_symbol(
            symbol=symbol,
            direction=close_direction,
            close_qty=float(qty),
            before=base_at,
        )
        details: dict[str, Any] = {
            "reason": reason,
            "broker_order_id": broker_order_id,
            "exit_channel": "session_close",
        }
        if closed_lots:
            details["closed_lots"] = closed_lots
        if strategy_name:
            details["entry_strategy_name"] = strategy_name
        self.record(
            "SESSION_CLOSE_TRIGGERED",
            symbol=symbol,
            strategy_name=strategy_name,
            strategy_type=strategy_type,
            side=side,
            qty=qty,
            price=price,
            trading_mode=trading_mode,
            broker_order_id=broker_order_id,
            message=reason,
            idempotency_key=self.session_close_idempotency_key(broker_order_id),
            details=details,
            created_at=base_at,
        )
        self.record_broker_order(
            symbol=symbol,
            side=side,
            qty=qty,
            broker_order_id=broker_order_id,
            status=status,
            trading_mode=trading_mode,
            strategy_name=strategy_name,
            strategy_type=strategy_type,
            price=price,
            close_reason=reason,
            created_at=base_at + timedelta(milliseconds=1),
        )
