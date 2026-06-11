"""API 全体で共有する汎用スキーマ。"""

from typing import Optional

from pydantic import BaseModel, Field


class SimpleResult(BaseModel):
    """操作結果の成否を返す汎用レスポンス。"""

    ok: bool = Field(description="操作が成功したか。", examples=[True])
    message: str = Field(description="補足メッセージ。", examples=["Done."])
