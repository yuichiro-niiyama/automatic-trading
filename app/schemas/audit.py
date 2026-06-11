"""監査ログ API 用のスキーマ。"""

import uuid
from datetime import datetime

from typing import Optional

from pydantic import BaseModel, ConfigDict, Field


class AuditLogResponse(BaseModel):
    """監査ログのレスポンス。"""

    id: uuid.UUID
    event_type: str = Field(description="イベント種別。", examples=["ORDER_CREATED"])
    entity_type: Optional[str] = Field(description="関連エンティティ種別。", examples=["order"])
    entity_id: Optional[str] = Field(description="関連エンティティの ID。")
    details: Optional[dict] = Field(description="追加詳細情報。")
    created_at: datetime

    model_config = ConfigDict(from_attributes=True)
