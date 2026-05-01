from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class MarketSnapshotResponse(BaseModel):
    """指定銘柄のマーケットスナップショット取得結果を表すレスポンス。"""

    status: str = Field(description="取得結果。成功時は ok、失敗時は error。", examples=["ok"])
    symbols: list[str] = Field(description="取得対象の銘柄コード一覧。", examples=[["US.AAPL"]])
    rows: list[dict[str, Any]] = Field(description="moomoo SDK から取得したスナップショット行。")
    message: str = Field(description="取得処理の補足メッセージ。", examples=["Market snapshot retrieved."])

    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "status": "ok",
                "symbols": ["US.AAPL"],
                "rows": [
                    {
                        "code": "US.AAPL",
                        "name": "Apple",
                        "last_price": 271.35,
                        "bid_price": 279.35,
                        "ask_price": 279.63,
                        "volume": 91848230,
                    }
                ],
                "message": "Market snapshot retrieved.",
            }
        }
    )
