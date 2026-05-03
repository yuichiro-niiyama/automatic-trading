import uuid
from datetime import datetime
from decimal import Decimal

from pydantic import BaseModel, ConfigDict, Field


class PaperOrderRequest(BaseModel):
    """模擬注文リクエスト。"""

    symbol: str = Field(description="銘柄コード。例: US.AAPL", examples=["US.AAPL"], max_length=20)
    side: str = Field(description="売買方向。BUY または SELL。", examples=["BUY"], pattern="^(BUY|SELL)$")
    order_type: str = Field(
        default="MARKET",
        description="注文種別。MARKET / LIMIT / NORMAL。",
        examples=["MARKET"],
        pattern="^(MARKET|LIMIT|NORMAL)$",
    )
    qty: int = Field(description="注文数量（整数）。", gt=0, examples=[10])
    limit_price: float | None = Field(
        default=None,
        description="指値価格。LIMIT 注文時に必須。",
        gt=0,
        examples=[250.0],
    )
    confirmed: bool = Field(
        default=False,
        description="live モード時の発注確認。true の場合のみ実際に発注される。paper モードでは無視。",
        examples=[False],
    )
    idempotency_key: str | None = Field(
        default=None,
        description="冪等性キー。同一キーの注文は重複作成されず既存注文が返る。シグナル重複実行防止に利用。",
        examples=["signal_buy_US.AAPL_[MASKED_PHONE]"],
        max_length=100,
    )
    strategy_name: str | None = Field(
        default=None,
        description="使用した戦略名。パフォーマンス分析に利用。",
        examples=["sma_crossover"],
        max_length=100,
    )


class PaperOrderResponse(BaseModel):
    """模擬注文レスポンス。"""

    id: uuid.UUID | None = None
    symbol: str
    side: str
    order_type: str
    qty: int
    limit_price: Decimal | None = None
    broker_order_id: str | None = None
    idempotency_key: str | None = None
    strategy_name: str | None = None
    filled_qty: int = 0
    filled_price: Decimal | None = None
    status: str
    message: str | None = None
    confirmation_required: bool = Field(
        default=False,
        description="確認待ち状態か。true の場合、confirmed=true で再リクエストが必要。",
        examples=[False],
    )
    created_at: datetime | None = None
    updated_at: datetime | None = None

    model_config = ConfigDict(from_attributes=True)


class CancelOrderResponse(BaseModel):
    """注文キャンセルレスポンス。"""

    order_id: uuid.UUID = Field(description="キャンセルされた注文の ID。")
    symbol: str = Field(description="注文の銘柄コード。")
    previous_status: str = Field(description="キャンセル前の注文ステータス。", examples=["PENDING"])
    current_status: str = Field(description="キャンセル後の注文ステータス。", examples=["CANCELED"])
    message: str = Field(description="キャンセル結果の補足メッセージ。", examples=["Order canceled."])
