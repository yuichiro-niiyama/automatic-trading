from dataclasses import dataclass
from decimal import Decimal
from enum import Enum

from app.models.order import Order


class FillDecision(str, Enum):
    FILL = "FILL"
    PARTIAL = "PARTIAL"
    PENDING = "PENDING"
    REJECT = "REJECT"


@dataclass
class FillResult:
    decision: FillDecision
    message: str
    fill_price: float | None = None
    filled_qty: int = 0


class ExecutionSimulator:
    """模擬約定をシミュレーションするサービス。部分約定に対応。"""

    def __init__(self, fill_ratio: float = 1.0) -> None:
        """fill_ratio は 0.0〜1.0。1.0 未満の場合、残数量の一部のみ約定（部分約定のシミュレーション用）。"""
        self.fill_ratio = max(0.0, min(1.0, fill_ratio))

    def evaluate(
        self,
        order: Order,
        current_price: float,
        bid_price: float | None = None,
        ask_price: float | None = None,
    ) -> FillResult:
        """現在価格から注文が約定するか判定する。

        部分約定時は FillDecision.PARTIAL を返し、filled_qty に約定数量を設定する。
        MARKET: 即時約定（買いは ask、売りは bid を優先）
        LIMIT: 買いは指値以下で約定、売りは指値以上で約定
        """
        remaining = order.qty - order.filled_qty
        if remaining <= 0:
            return FillResult(FillDecision.FILL, "Order already fully filled.", fill_price=None, filled_qty=0)

        fillable_qty = max(1, int(remaining * self.fill_ratio)) if self.fill_ratio < 1.0 else remaining

        if order.order_type == "MARKET":
            return self._fill(order, current_price, bid_price, ask_price, fillable_qty)

        if order.order_type == "LIMIT" and order.limit_price is not None:
            limit = float(order.limit_price)
            if (order.side == "BUY" and current_price <= limit) or (order.side == "SELL" and current_price >= limit):
                return self._fill(order, current_price, bid_price, ask_price, fillable_qty)
            return FillResult(
                FillDecision.PENDING,
                f"Limit not met: current {current_price}, limit {limit}. Remaining: {remaining}",
            )

        return self._fill(order, current_price, bid_price, ask_price, fillable_qty)

    @staticmethod
    def _fill(
        order: Order,
        current_price: float,
        bid_price: float | None,
        ask_price: float | None,
        fillable_qty: int,
    ) -> FillResult:
        """fillable_qty 分だけ約定させる。全量なら FILL、一部なら PARTIAL。"""
        fill_price = current_price
        if order.side == "BUY" and ask_price:
            fill_price = ask_price
        elif order.side == "SELL" and bid_price:
            fill_price = bid_price

        remaining = order.qty - order.filled_qty
        actual_fill = min(fillable_qty, remaining)

        if actual_fill >= remaining:
            return FillResult(FillDecision.FILL, f"Fully filled at {fill_price}", fill_price, actual_fill)
        else:
            return FillResult(
                FillDecision.PARTIAL,
                f"Partially filled {actual_fill}/{remaining} at {fill_price}",
                fill_price,
                actual_fill,
            )
