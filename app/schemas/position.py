import uuid
from datetime import datetime
from decimal import Decimal

from typing import Optional

from pydantic import BaseModel, ConfigDict, Field


class PaperPositionResponse(BaseModel):
    """moomoo直参照のポジションレスポンス。"""

    id: uuid.UUID = Field(description="ポジションの一意識別子（moomoo position_id から生成したUUID）。")
    symbol: str = Field(description="銘柄コード。例: US.AAPL", examples=["US.AAPL"])
    qty: float = Field(description="保有数量（株）。正は買い、負は空売り。小数可。", examples=[10.5])
    avg_cost_price: Decimal = Field(description="平均取得単価（moomoo cost_price）。", examples=["250.00"])
    current_price: Optional[Decimal] = Field(default=None, description="現在値（moomoo nominal_price）。取得失敗時は null。", examples=["255.50"])
    market_value: Optional[Decimal] = Field(default=None, description="時価評価額（moomoo market_val を正とする）。", examples=["[MASKED_PHONE]"])
    unrealized_pl: Optional[Decimal] = Field(default=None, description="評価損益（moomoo unrealized_pl）。", examples=["50.00"])
    pl_ratio: Optional[Decimal] = Field(default=None, description="評価損益率（moomoo pl_ratio、小数表現）。", examples=["0.02"])
    today_pl_val: Optional[Decimal] = Field(default=None, description="本日損益（moomoo today_pl_val）。", examples=["10.00"])
    pending_qty: float = Field(default=0, description="未約定の注文数量（買い注文は正、売り注文は負）。小数可。", examples=[10.5])
    auto_trade_enabled: bool = Field(
        default=True,
        description="自動売買対象フラグ。False のときこの保有ポジションは自動売買・自動損切/利確から除外される。",
        examples=[True],
    )
    updated_at: datetime = Field(description="最終更新日時（UTC）。")

    model_config = ConfigDict(from_attributes=True)


class PaperPositionSummaryResponse(BaseModel):
    """moomoo直参照のポジション一覧＋資金サマリ。"""

    positions: list[PaperPositionResponse] = Field(description="保有ポジション一覧（moomoo position_list_query ベース）。")
    total_market_value: Decimal = Field(description="保有ポジションの時価評価額（moomoo market_val 合計）。")
    available_cash: Decimal = Field(description="預り金（moomoo accinfo_query.available_cash）。")
    total_assets: Optional[Decimal] = Field(default=None, description="資産総額（moomoo accinfo_query.total_assets）。", examples=["[MASKED_PHONE]"])
    account_market_val: Optional[Decimal] = Field(default=None, description="口座時価評価額（moomoo accinfo_query.market_val）。", examples=["[MASKED_PHONE]"])
    account_unrealized_pl: Optional[Decimal] = Field(default=None, description="口座評価損益（moomoo accinfo_query.unrealized_pl）。", examples=["37.35"])
    message: str = Field(default="ok")


class PositionSyncItem(BaseModel):
    """ポジション同期の1件ごとの変更。"""

    symbol: str = Field(description="銘柄コード。", examples=["US.AAPL"])
    action: str = Field(description="変更種別。added / updated / removed。", examples=["added"])
    old_qty: Optional[float] = Field(default=None, description="変更前の数量。新規の場合は null。", examples=[0])
    new_qty: float = Field(description="変更後の数量。", examples=[10.5])
    old_cost_price: Optional[Decimal] = Field(default=None, description="変更前の平均取得単価。", examples=["250.00"])
    new_cost_price: Optional[Decimal] = Field(default=None, description="変更後の平均取得単価。", examples=["255.00"])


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
    previous_status: Optional[str] = Field(default=None, description="変更前の内部ステータス。", examples=["PENDING"])
    new_status: str = Field(description="変更後の内部ステータス。", examples=["FILLED"])


class OrderSyncResponse(BaseModel):
    """注文同期の結果。"""

    status: str = Field(description="同期結果。ok または error。")
    created: list[OrderSyncItem] = Field(default_factory=list)
    updated: list[OrderSyncItem] = Field(default_factory=list)
    unchanged_count: int = Field(default=0)
    message: str = Field(default="ok")


class PositionAutoTradeToggleRequest(BaseModel):
    """保有ポジションの自動売買フラグ更新リクエスト。"""

    auto_trade_enabled: bool = Field(
        description="True で自動売買対象、False で除外する。",
        examples=[False],
    )


class PositionAutoTradeToggleResponse(BaseModel):
    """保有ポジションの自動売買フラグ更新結果。

    特定の保有ポジションのみ自動売買から除外する機能の応答に使用する。
    """

    symbol: str = Field(description="対象銘柄コード。", examples=["US.AAPL"])
    auto_trade_enabled: bool = Field(description="更新後の自動売買フラグ。True で自動売買対象。")
    message: str = Field(description="補足メッセージ。", examples=["Position auto-trade setting updated."])
