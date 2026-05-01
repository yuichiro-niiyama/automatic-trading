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


class MarketCandlesResponse(BaseModel):
    """指定銘柄のローソク足取得結果を表すレスポンス。"""

    status: str = Field(description="取得結果。成功時は ok、失敗時は error。", examples=["ok"])
    symbol: str = Field(description="取得対象の銘柄コード。", examples=["US.AAPL"])
    ktype: str = Field(description="足種別。", examples=["K_1M"])
    count: int = Field(description="取得件数。", examples=[100])
    rows: list[dict[str, Any]] = Field(description="ローソク足データ。")
    message: str = Field(description="取得処理の補足メッセージ。", examples=["Market candles retrieved."])

    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "status": "ok",
                "symbol": "US.AAPL",
                "ktype": "K_1M",
                "count": 2,
                "rows": [
                    {
                        "code": "US.AAPL",
                        "time_key": "2026-05-01 20:30:00",
                        "open": 271.0,
                        "close": 271.35,
                        "high": 271.5,
                        "low": 270.9,
                        "volume": 15234,
                    }
                ],
                "message": "Market candles retrieved.",
            }
        }
    )
