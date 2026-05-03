"""監査ログ API 用のスキーマ。"""

import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field


class AuditLogResponse(BaseModel):
    """監査ログのレスポンス。"""

    id: uuid.UUID
    event_type: str = Field(description="イベント種別。", examples=["ORDER_CREATED"])
    entity_type: str | None = Field(description="関連エンティティ種別。", examples=["order"])
    entity_id: str | None = Field(description="関連エンティティの ID。")
    details: dict | None = Field(description="追加詳細情報。")
    created_at: datetime

    model_config = ConfigDict(from_attributes=True)
