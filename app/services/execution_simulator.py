from dataclasses import dataclass
from decimal import Decimal
from enum import Enum

from app.models.order import Order


class FillDecision(str, Enum):
    FILL = "FILL"
    PENDING = "PENDING"
    REJECT = "REJECT"


@dataclass
class FillResult:
    decision: FillDecision
    message: str
    fill_price: float | None = None


class ExecutionSimulator:
    """模擬約定をシミュレーションするサービス。"""

    def evaluate(
        self,
        order: Order,
        current_price: float,
        bid_price: float | None = None,
        ask_price: float | None = None,
    ) -> FillResult:
        """現在価格から注文が約定するか判定する。

        MARKET: 即時約定（買いは ask、売りは bid を優先）
        LIMIT: 買いは指値以下で約定、売りは指値以上で約定
        """

        if order.order_type == "MARKET":
            fill_price = current_price
            if order.side == "BUY" and ask_price:
                fill_price = ask_price
            elif order.side == "SELL" and bid_price:
                fill_price = bid_price
            return FillResult(FillDecision.FILL, f"Market order filled at {fill_price}", fill_price)

        if order.order_type == "LIMIT" and order.limit_price is not None:
            limit = float(order.limit_price)
            if order.side == "BUY" and current_price <= limit:
                return FillResult(FillDecision.FILL, f"Limit buy filled at {current_price}", current_price)
            if order.side == "SELL" and current_price >= limit:
                return FillResult(FillDecision.FILL, f"Limit sell filled at {current_price}", current_price)
            return FillResult(
                FillDecision.PENDING,
                f"Limit not met: current {current_price}, limit {limit}",
            )

        return FillResult(FillDecision.FILL, f"Order filled at {current_price}", current_price)
