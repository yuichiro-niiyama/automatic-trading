"""全ポジション終場決済。TradingService から切り出した。"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from app.services.broker.order_helpers import sync_order_with_retry
from app.services.trading import entry_attribution

if TYPE_CHECKING:
    from app.services.trading.service import TradingService

logger = logging.getLogger(__name__)


class TradingSessionClose:
    """取引セッション終了時の全ポジション成行決済を担当する。"""

    def __init__(self, service: "TradingService") -> None:
        """Args:
            service: 親 TradingService。
        """
        self._svc = service

    def close_all(self, reason: str = "session_close") -> dict:
        """全保有ポジションを成行決済する。

        ブローカー建玉を走査し、各銘柄に反対売買の MARKET 注文を発行する。
        約定同期後に分析ログへセッション終了イベントを記録する。

        Args:
            reason: 決済理由コード（分析ログ・監査用）。

        Returns:
            closed_count / failed_count / closed_symbols / failed_symbols / reason を含む辞書。
        """
        broker_resp = self._svc.broker.get_positions()
        if broker_resp.status != "ok":
            return {
                "closed_count": 0,
                "failed_count": 0,
                "closed_symbols": [],
                "message": f"Broker position fetch failed: {broker_resp.message}",
            }

        closed: list[str] = []
        failed: list[str] = []

        for bp in broker_resp.positions:
            symbol = str(bp.get("code", ""))
            qty = float(bp.get("qty", 0) or 0)
            if qty == 0 or not symbol:
                continue

            # ロングは SELL、ショートは BUY で決済
            side = "SELL" if qty > 0 else "BUY"
            order_qty = abs(qty)
            result = self._svc.broker.place_order(
                symbol=symbol,
                side=side,
                order_type="MARKET",
                qty=order_qty,
            )
            if result["status"] != "ok":
                logger.error(
                    "Auto-close order REJECTED: %s %s qty=%s reason=%s",
                    symbol, side, order_qty, result.get("message", "unknown"),
                )
                failed.append(symbol)
                continue

            broker_order_id = result["broker_order_id"]
            self._svc.audit.log("POSITION_CLOSED", "order", broker_order_id, {
                "symbol": symbol,
                "qty": order_qty,
                "side": side,
                "reason": reason,
                "broker_order_id": broker_order_id,
            })

            synced = sync_order_with_retry(self._svc.broker, broker_order_id)
            status = synced.status if synced else "PENDING"
            fill_price = float(synced.filled_price) if synced and synced.filled_price else None
            entry = entry_attribution.get_entry(symbol) or self._svc.analytics.lookup_entry_strategy(symbol)
            strategy_name = entry.get("strategy_name") if entry else None
            strategy_type = entry.get("strategy_type") if entry else None
            close_label = reason
            if reason == "auto_session_close":
                close_label = "取引セッション終了前の自動決済（Bot設定）"
            self._svc.analytics.record_session_close(
                symbol=symbol,
                side=side,
                qty=order_qty,
                broker_order_id=broker_order_id,
                status=status,
                trading_mode=self._svc.trading_mode,
                reason=close_label,
                strategy_name=strategy_name,
                strategy_type=strategy_type,
                price=fill_price,
            )
            entry_attribution.clear_entry(symbol)

            # 約定済みのみ成功カウント（PENDING は failed 扱い）
            if synced and synced.status in ("FILLED", "PARTIAL"):
                closed.append(symbol)
            else:
                failed.append(symbol)

        return {
            "closed_count": len(closed),
            "failed_count": len(failed),
            "closed_symbols": closed,
            "failed_symbols": failed,
            "reason": reason,
        }
