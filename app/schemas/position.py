import uuid
from datetime import datetime
from decimal import Decimal

from pydantic import BaseModel, ConfigDict, Field


class PaperPositionResponse(BaseModel):
    """模擬ポジションレスポンス。"""

    id: uuid.UUID
    symbol: str
    qty: int
    avg_cost_price: Decimal
    updated_at: datetime

    model_config = ConfigDict(from_attributes=True)


class PaperPositionSummaryResponse(BaseModel):
    """模擬ポジション一覧＋資金サマリ。"""

    positions: list[PaperPositionResponse] = Field(description="保有ポジション一覧。")
    total_market_value: Decimal = Field(description="保有ポジションの時価総額。")
    available_cash: Decimal = Field(description="利用可能資金（概算）。")
    message: str = Field(default="ok")
