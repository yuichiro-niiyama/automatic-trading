import uuid
from datetime import datetime
from decimal import Decimal

from pydantic import BaseModel, ConfigDict, Field


class PaperPositionResponse(BaseModel):
    """模擬ポジションレスポンス。"""

    id: uuid.UUID = Field(description="ポジションの一意識別子。")
    symbol: str = Field(description="銘柄コード。例: US.AAPL", examples=["US.AAPL"])
    qty: int = Field(description="保有数量（株）。正の整数。", examples=[10])
    avg_cost_price: Decimal = Field(description="平均取得単価。", examples=["250.00"])
    current_price: Decimal | None = Field(default=None, description="現在価格。取得失敗時は null。", examples=["255.50"])
    market_value: Decimal | None = Field(default=None, description="当該ポジションの時価評価額。", examples=["2555.00"])
    updated_at: datetime = Field(description="最終更新日時（UTC）。")

    model_config = ConfigDict(from_attributes=True)


class PaperPositionSummaryResponse(BaseModel):
    """模擬ポジション一覧＋資金サマリ。"""

    positions: list[PaperPositionResponse] = Field(description="保有ポジション一覧。")
    total_market_value: Decimal = Field(description="保有ポジションの時価総額。")
    available_cash: Decimal = Field(description="利用可能資金（概算）。")
    message: str = Field(default="ok")


class PositionSyncItem(BaseModel):
    """ポジション同期の1件ごとの変更。"""

    symbol: str = Field(description="銘柄コード。", examples=["US.AAPL"])
    action: str = Field(description="変更種別。added / updated / removed。", examples=["added"])
    old_qty: int | None = Field(default=None, description="変更前の数量。新規の場合は null。", examples=[0])
    new_qty: int = Field(description="変更後の数量。", examples=[10])
    old_cost_price: Decimal | None = Field(default=None, description="変更前の平均取得単価。", examples=["250.00"])
    new_cost_price: Decimal | None = Field(default=None, description="変更後の平均取得単価。", examples=["255.00"])


class PositionSyncResponse(BaseModel):
    """ポジション同期の結果。"""

    status: str = Field(description="同期結果。ok または error。")
    added: list[PositionSyncItem] = Field(default_factory=list)
    updated: list[PositionSyncItem] = Field(default_factory=list)
    removed: list[PositionSyncItem] = Field(default_factory=list)
    message: str = Field(default="ok")


class OrderSyncItem(BaseModel):
    """注文同期の1件ごとの変更。"""

    broker_order_id: str = Field(description="moomoo 側の注文 ID。", examples=["ORD-[MASKED_PHONE]"])
    symbol: str = Field(description="銘柄コード。", examples=["US.AAPL"])
    side: str = Field(description="売買方向。", examples=["BUY"])
    action: str = Field(description="変更種別。created / updated / unchanged。", examples=["created"])
    previous_status: str | None = Field(default=None, description="変更前の内部ステータス。", examples=["PENDING"])
    new_status: str = Field(description="変更後の内部ステータス。", examples=["FILLED"])


class OrderSyncResponse(BaseModel):
    """注文同期の結果。"""

    status: str = Field(description="同期結果。ok または error。")
    created: list[OrderSyncItem] = Field(default_factory=list)
    updated: list[OrderSyncItem] = Field(default_factory=list)
    unchanged_count: int = Field(default=0)
    message: str = Field(default="ok")
