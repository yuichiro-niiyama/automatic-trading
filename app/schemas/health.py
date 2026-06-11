from typing import Optional

from pydantic import BaseModel


class HealthResponse(BaseModel):
    """ヘルスチェック API のレスポンス。"""

    status: str
    database: str
