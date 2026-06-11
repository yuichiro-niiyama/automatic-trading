import uuid
from datetime import datetime
from typing import Any

from typing import Optional

from pydantic import BaseModel, ConfigDict, Field


class StrategyConfigCreate(BaseModel):
    """戦略設定の作成リクエスト。"""

    name: str = Field(description="戦略名。", examples=["SMA Crossover - AAPL"], max_length=100)
    strategy_type: str = Field(description="戦略種別。", examples=["sma_crossover"], max_length=50)
    parameters: dict[str, Any] = Field(
        description="戦略パラメータ。例: {\"short_window\": 5, \"long_window\": 20}",
        examples=[{"short_window": 5, "long_window": 20}],
    )


class StrategyConfigUpdate(BaseModel):
    """戦略設定の部分更新リクエスト。"""

    name: Optional[str] = Field(default=None, max_length=100)
    parameters: Optional[dict[str, Any]] = None


class StrategyConfigResponse(BaseModel):
    """戦略設定のレスポンス。"""

    id: uuid.UUID
    name: str
    strategy_type: str
    parameters: dict[str, Any]
    created_at: datetime
    updated_at: datetime

    model_config = ConfigDict(from_attributes=True)
