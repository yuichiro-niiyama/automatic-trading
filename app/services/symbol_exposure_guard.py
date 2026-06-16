"""銘柄の建玉状態を判定し、二重エントリーを根本から防ぐ。

原則:
- ブローカー実ポジションを最優先
- 分析DBの未決済ロットを補助（ブローカー反映遅延時）
- 未決済の建玉注文（pending）があれば新規建玉禁止
- ロットが1つでも開いていれば、同方向の新規建玉は常に禁止
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from enum import Enum
from typing import Optional, TYPE_CHECKING

from app.services.broker_order_helpers import pending_qty_for_symbol

if TYPE_CHECKING:
    from app.interfaces.broker_gateway import BrokerGateway
    from app.services.trade_analytics_service import TradeAnalyticsService

logger = logging.getLogger(__name__)


class EntryIntent(str, Enum):
    """注文の意図分類。"""

    OPEN_LONG = "open_long"
    OPEN_SHORT = "open_short"
    CLOSE_LONG = "close_long"
    COVER_SHORT = "cover_short"
    OTHER = "other"


@dataclass(frozen=True)
class ExposureSnapshot:
    """銘柄の建玉スナップショット。"""

    symbol: str
    broker_qty: float
    open_long_lots: float
    open_short_lots: float
    pending_buy: float
    pending_sell: float

    @property
    def has_long(self) -> bool:
        return self.broker_qty > 1e-9 or self.open_long_lots > 1e-9

    @property
    def has_short(self) -> bool:
        return self.broker_qty < -1e-9 or self.open_short_lots > 1e-9

    @property
    def is_flat(self) -> bool:
        return not self.has_long and not self.has_short


class SymbolExposureGuard:
    """銘柄ごとの建玉ガード（二重エントリー防止の単一窓口）。"""

    def __init__(
        self,
        analytics: TradeAnalyticsService,
        broker: BrokerGateway,
    ) -> None:
        self.analytics = analytics
        self.broker = broker

    def classify_intent(
        self,
        side: str,
        broker_qty: float,
        *,
        open_long_lots: float = 0.0,
        open_short_lots: float = 0.0,
    ) -> EntryIntent:
        """注文 side と建玉状態から意図を分類（DB未決済ロットを含む）。"""
        s = (side or "").upper()
        if s == "BUY":
            if broker_qty < -1e-9 or open_short_lots > 1e-9:
                return EntryIntent.COVER_SHORT
            return EntryIntent.OPEN_LONG
        if s == "SELL":
            if broker_qty > 1e-9 or open_long_lots > 1e-9:
                return EntryIntent.CLOSE_LONG
            return EntryIntent.OPEN_SHORT
        return EntryIntent.OTHER

    def classify_intent_for_symbol(
        self,
        symbol: str,
        side: str,
        *,
        broker_qty: Optional[float] = None,
    ) -> EntryIntent:
        """銘柄の最新建玉を見て意図を分類する。"""
        exp = self.snapshot(symbol, broker_qty=broker_qty)
        return self.classify_intent(
            side,
            exp.broker_qty,
            open_long_lots=exp.open_long_lots,
            open_short_lots=exp.open_short_lots,
        )

    def snapshot(
        self,
        symbol: str,
        *,
        broker_qty: Optional[float] = None,
        open_order_rows: Optional[list[dict]] = None,
    ) -> ExposureSnapshot:
        """最新の建玉状態を取得する（ブローカーは都度再取得）。"""
        if broker_qty is None:
            broker_qty = self._fetch_broker_qty(symbol)
        rows = open_order_rows
        if rows is None:
            resp = self.broker.get_orders(history=False)
            rows = resp.orders if resp.status == "ok" else []
        return ExposureSnapshot(
            symbol=symbol,
            broker_qty=broker_qty,
            open_long_lots=self.analytics.get_open_lot_qty(symbol, "long"),
            open_short_lots=self.analytics.get_open_lot_qty(symbol, "short"),
            pending_buy=pending_qty_for_symbol(rows, symbol, "BUY"),
            pending_sell=pending_qty_for_symbol(rows, symbol, "SELL"),
        )

    def block_reason_for_new_entry(
        self,
        symbol: str,
        side: str,
        *,
        open_order_rows: Optional[list[dict]] = None,
    ) -> Optional[str]:
        """新規建玉（ロング/ショート）が禁止される理由。許可なら None。"""
        exp = self.snapshot(symbol, open_order_rows=open_order_rows)
        intent = self.classify_intent(side, exp.broker_qty)
        if intent not in (EntryIntent.OPEN_LONG, EntryIntent.OPEN_SHORT):
            return None

        if intent == EntryIntent.OPEN_LONG:
            if exp.has_long:
                return "既にロング建玉あり（二重エントリー禁止）"
            if exp.has_short:
                return "ショート建玉あり。新規ロングではなく買戻しが必要"
            if exp.pending_buy > 0:
                return f"未約定の買い注文あり（qty={exp.pending_buy}）"
            if self.analytics.repo.has_recent_entry_fill(symbol, "BUY", within_seconds=600):
                return "直近10分以内に同一銘柄の買い建玉あり"
            if self.analytics.repo.has_pending_entry_order(symbol, "BUY", within_seconds=600):
                return "直近10分以内に同一銘柄の買い注文あり"

        if intent == EntryIntent.OPEN_SHORT:
            if exp.has_short:
                return "既にショート建玉あり（二重エントリー禁止）"
            if exp.has_long:
                return "ロング建玉あり。新規ショートではなく売り決済が必要"
            if exp.pending_sell > 0:
                return f"未約定の売り注文あり（qty={exp.pending_sell}）"
            if self.analytics.repo.has_recent_entry_fill(symbol, "SELL", within_seconds=600):
                return "直近10分以内に同一銘柄の売り建玉あり"
            if self.analytics.repo.has_pending_entry_order(symbol, "SELL", within_seconds=600):
                return "直近10分以内に同一銘柄の売り注文あり"

        return None

    def _fetch_broker_qty(self, symbol: str) -> float:
        resp = self.broker.get_positions()
        if resp.status != "ok":
            return 0.0
        for bp in resp.positions:
            if str(bp.get("code", "")) == symbol:
                return float(bp.get("qty", 0) or 0)
        return 0.0
