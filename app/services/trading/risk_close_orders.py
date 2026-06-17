"""リスク決済注文の発行・取消。RiskService から切り出した。"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import TYPE_CHECKING

from app.core.trading_constants import RISK_CLOSE_PRICE_DIFF_RATIO, RISK_REJECTED_COOLDOWN_SEC
from app.services.broker.order_helpers import filter_open_orders
from app.services.trading.risk import CloseOrderResult

if TYPE_CHECKING:
    from app.services.trading.risk import RiskService

from types import SimpleNamespace


class RiskCloseOrders:
    """損切・利確・緊急停止時の決済注文を担当する。"""

    def __init__(self, service: "RiskService") -> None:
        """Args:
            service: 親 RiskService。
        """
        self._svc = service

    def _close_side_for_position(self, pos: SimpleNamespace) -> str:
        """ポジション数量から決済注文の side を返す。

        Args:
            pos: qty を持つポジションスナップショット。

        Returns:
            ロングなら SELL、ショートなら BUY。
        """
        return "SELL" if pos.qty > 0 else "BUY"

    def _has_pending_close(self, symbol: str) -> bool:
        """指定銘柄に未決済の決済方向注文があるか。

        Args:
            symbol: 銘柄コード。

        Returns:
            決済方向の未決済注文があれば True。
        """
        pos = next((p for p in self._svc._fetch_broker_positions() if p.symbol == symbol), None)
        if pos is None:
            return False
        close_side = self._close_side_for_position(pos)
        for row in self._svc._fetch_open_orders():
            if str(row.get("code", "")) != symbol:
                continue
            if str(row.get("trd_side", "")).upper() == close_side:
                return True
        return False

    def _has_recent_rejected_close(self, symbol: str) -> bool:
        """直近の REJECTED 決済クールダウン中か。

        Args:
            symbol: 銘柄コード。

        Returns:
            クールダウン期間内なら True。
        """
        rejected_at = self._svc._rejected_close_at.get(symbol)
        if rejected_at is None:
            return False
        cutoff = datetime.now(timezone.utc) - timedelta(seconds=RISK_REJECTED_COOLDOWN_SEC)
        return rejected_at >= cutoff

    def _create_close_order(
        self, pos: SimpleNamespace, current_price: float, label: str = "Risk Close",
    ) -> CloseOrderResult:
        """ポジション決済注文を moomoo 経由で発行する。

        Args:
            pos: 決済対象ポジション。
            current_price: 現在価格（指値算出・分析記録用）。
            label: ログ・分析用ラベル（Stop Loss / Take Profit 判定に使用）。

        Returns:
            発注結果を含む CloseOrderResult。
        """
        if pos.qty > 0:
            side = "SELL"
            qty = abs(pos.qty)
        else:
            side = "BUY"
            qty = abs(pos.qty)

        order_type, limit_price, session, unsupported_eth = self._svc.mode_policy.resolve_close_order_params(current_price)
        if unsupported_eth:
            self._svc._rejected_close_at[pos.symbol] = datetime.now(timezone.utc)
            return CloseOrderResult(
                symbol=pos.symbol,
                status="REJECTED",
                message="Broker rejected: paper account does not support ETH stop-loss/take-profit close.",
            )

        result = self._svc.broker.place_order(
            symbol=pos.symbol,
            side=side,
            order_type=order_type,
            qty=qty,
            price=limit_price,
            session=session,
        )
        if result["status"] != "ok":
            self._svc._rejected_close_at[pos.symbol] = datetime.now(timezone.utc)
            return CloseOrderResult(
                symbol=pos.symbol,
                status="REJECTED",
                message=f"Broker rejected: {result['message']}",
            )

        broker_order_id = result["broker_order_id"]
        from app.services.broker.order_helpers import sync_order_with_retry

        synced = sync_order_with_retry(self._svc.broker, broker_order_id)
        status = synced.status if synced else "PENDING"
        message = "Risk management close."
        if synced:
            message = f"Broker status: {status}"

        entry = self._svc._resolve_entry_attribution(pos.symbol)
        entry_name = entry.get("strategy_name") if entry else None
        entry_type = entry.get("strategy_type") if entry else None
        close_reason = "stop_loss" if "Stop Loss" in label else "take_profit"
        self._svc.analytics.record_broker_order(
            symbol=pos.symbol,
            side=side,
            qty=qty,
            broker_order_id=broker_order_id,
            status=status,
            trading_mode=self._svc.trading_mode,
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
        """セッション不整合や価格乖離のある未約定決済注文を取消する。

        指値が現在価格から大きく乖離している、または注文タイプが
        モードポリシーと不一致の場合に既存注文をキャンセルする。

        Args:
            symbol: 対象銘柄。
            current_price: 現在価格（乖離判定用）。
        """
        pos = next((p for p in self._svc._fetch_broker_positions() if p.symbol == symbol), None)
        if pos is None:
            return
        close_side = self._close_side_for_position(pos)
        pending_row = None
        for row in self._svc._fetch_open_orders():
            if str(row.get("code", "")) != symbol:
                continue
            if str(row.get("trd_side", "")).upper() == close_side:
                pending_row = row
                break
        if pending_row is None:
            return

        desired_order_type, desired_limit_price, _session, unsupported_eth = (
            self._svc.mode_policy.resolve_close_order_params(current_price)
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
                # 乖離が閾値以上なら古い指値をキャンセルして再発注を促す
                should_replace = diff_ratio >= RISK_CLOSE_PRICE_DIFF_RATIO

        if not should_replace:
            return

        broker_order_id = str(pending_row.get("order_id", ""))
        if broker_order_id:
            cancel = self._svc.broker.cancel_order(broker_order_id)
            if cancel.get("status") != "ok":
                return
