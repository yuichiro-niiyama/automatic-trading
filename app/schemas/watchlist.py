import uuid
from datetime import datetime

from typing import Optional

from pydantic import BaseModel, ConfigDict, Field


class WatchlistItemCreate(BaseModel):
    """監視銘柄の作成リクエスト。"""

    symbol: str = Field(description="監視銘柄コード。例: US.AAPL", examples=["US.AAPL"], max_length=20)
    name: str = Field(description="銘柄名。例: Apple Inc.", examples=["Apple Inc."], max_length=100)
    market: str = Field(default="US", description="市場。", examples=["US"], max_length=10)


class WatchlistItemResponse(BaseModel):
    """監視銘柄のレスポンス。"""

    id: uuid.UUID
    symbol: str
    name: str
    market: str
    created_at: datetime

    model_config = ConfigDict(from_attributes=True)
