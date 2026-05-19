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
    qty: float = Field(description="注文数量。小数点以下も指定可能。", gt=0, examples=[10.5])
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
    session: str | None = Field(
        default=None,
        description="注文セッション。US株で時間外取引を明示する場合に指定（RTH/ETH/ALL/NONE）。",
        examples=["ETH"],
        pattern="^(RTH|ETH|ALL|NONE)$",
    )


class PaperOrderResponse(BaseModel):
    """模擬注文レスポンス。"""

    id: uuid.UUID | None = Field(default=None, description="注文の一意識別子。")
    symbol: str = Field(description="銘柄コード。例: US.AAPL", examples=["US.AAPL"])
    side: str = Field(description="売買方向。BUY または SELL。", examples=["BUY"])
    order_type: str = Field(description="注文種別。MARKET / LIMIT / NORMAL。", examples=["MARKET"])
    qty: float = Field(description="注文数量。小数点以下も表示される。", examples=[10.5])
    limit_price: Decimal | None = Field(default=None, description="指値価格。LIMIT 注文時に設定。", examples=["250.00"])
    broker_order_id: str | None = Field(default=None, description="moomoo 側の注文 ID。", examples=["ORD-00123456"])
    idempotency_key: str | None = Field(default=None, description="重複発注防止用の冪等性キー。", examples=["signal_buy_US.AAPL_[MASKED_PHONE]"])
    strategy_name: str | None = Field(default=None, description="使用した戦略名。", examples=["sma_crossover"])
    filled_qty: float = Field(default=0, description="約定済み数量。", examples=[5.5])
    filled_price: Decimal | None = Field(default=None, description="約定平均価格。", examples=["255.50"])
    status: str = Field(description="注文ステータス。PENDING / FILLED / PARTIAL / CANCELED / REJECTED。", examples=["FILLED"])
    message: str | None = Field(default=None, description="補足メッセージ。", examples=["Order filled."])
    confirmation_required: bool = Field(
        default=False,
        description="確認待ち状態か。true の場合、confirmed=true で再リクエストが必要。",
        examples=[False],
    )
    created_at: datetime | None = Field(default=None, description="注文作成日時（UTC）。")
    updated_at: datetime | None = Field(default=None, description="最終更新日時（UTC）。")

    model_config = ConfigDict(from_attributes=True)


class CancelOrderResponse(BaseModel):
    """注文キャンセルレスポンス。"""

    order_id: uuid.UUID = Field(description="キャンセルされた注文の ID。")
    symbol: str = Field(description="注文の銘柄コード。")
    previous_status: str = Field(description="キャンセル前の注文ステータス。", examples=["PENDING"])
    current_status: str = Field(description="キャンセル後の注文ステータス。", examples=["CANCELED"])
    message: str = Field(description="キャンセル結果の補足メッセージ。", examples=["Order canceled."])
