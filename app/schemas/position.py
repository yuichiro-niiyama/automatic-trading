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
    current_price: Decimal | None = Field(default=None, description="現在価格。取得失敗時は null。")
    market_value: Decimal | None = Field(default=None, description="当該ポジションの時価評価額。")
    updated_at: datetime

    model_config = ConfigDict(from_attributes=True)


class PaperPositionSummaryResponse(BaseModel):
    """模擬ポジション一覧＋資金サマリ。"""

    positions: list[PaperPositionResponse] = Field(description="保有ポジション一覧。")
    total_market_value: Decimal = Field(description="保有ポジションの時価総額。")
    available_cash: Decimal = Field(description="利用可能資金（概算）。")
    message: str = Field(default="ok")


class PositionSyncItem(BaseModel):
    """ポジション同期の1件ごとの変更。"""

    symbol: str = Field(description="銘柄コード。")
    action: str = Field(description="変更種別。added / updated / removed。")
    old_qty: int | None = Field(default=None, description="変更前の数量。新規の場合は null。")
    new_qty: int = Field(description="変更後の数量。")
    old_cost_price: Decimal | None = Field(default=None, description="変更前の平均取得単価。")
    new_cost_price: Decimal | None = Field(default=None, description="変更後の平均取得単価。")


class PositionSyncResponse(BaseModel):
    """ポジション同期の結果。"""

    status: str = Field(description="同期結果。ok または error。")
    added: list[PositionSyncItem] = Field(default_factory=list)
    updated: list[PositionSyncItem] = Field(default_factory=list)
    removed: list[PositionSyncItem] = Field(default_factory=list)
    message: str = Field(default="ok")


class OrderSyncItem(BaseModel):
    """注文同期の1件ごとの変更。"""

    broker_order_id: str = Field(description="moomoo 側の注文 ID。")
    symbol: str = Field(description="銘柄コード。")
    side: str = Field(description="売買方向。")
    action: str = Field(description="変更種別。created / updated / unchanged。")
    previous_status: str | None = Field(default=None, description="変更前の内部ステータス。")
    new_status: str = Field(description="変更後の内部ステータス。")


class OrderSyncResponse(BaseModel):
    """注文同期の結果。"""

    status: str = Field(description="同期結果。ok または error。")
    created: list[OrderSyncItem] = Field(default_factory=list)
    updated: list[OrderSyncItem] = Field(default_factory=list)
    unchanged_count: int = Field(default=0)
    message: str = Field(default="ok")
