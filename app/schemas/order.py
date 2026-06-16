"""模擬注文リクエスト。"""

from datetime import datetime
from decimal import Decimal
from typing import Literal

from typing import Optional

from pydantic import BaseModel, ConfigDict, Field, model_validator


class OrderRequest(BaseModel):
    """paper/live 共通の注文リクエスト。

    サイズ指定は **株数（qty）** または **USD 金額（order_notional_usd）** のいずれか。
    金額指定時は moomoo へ送る前に株価から株数へ自動換算する。
    """

    symbol: str = Field(description="銘柄コード。例: US.AAPL", examples=["US.AAPL"], max_length=20)
    side: str = Field(description="売買方向。BUY または SELL。", examples=["BUY"], pattern="^(BUY|SELL)$")
    order_type: str = Field(
        default="MARKET",
        description="注文種別。MARKET / LIMIT / NORMAL。",
        examples=["MARKET"],
        pattern="^(MARKET|LIMIT|NORMAL)$",
    )
    qty: Optional[float] = Field(
        default=None,
        description="注文数量（株）。小数可。金額指定と同時指定時は金額が優先される。",
        gt=0,
        examples=[10.5],
    )
    order_notional_usd: Optional[float] = Field(
        default=None,
        description="USD 建ての注文金額。株価から株数を自動計算する。",
        gt=0,
        examples=[50.0],
    )
    use_symbol_budget: bool = Field(
        default=False,
        description="true のとき bot_settings の base_capital（USD）× max_capital_per_symbol_pct を注文金額に使う。",
        examples=[False],
    )
    limit_price: Optional[float] = Field(
        default=None,
        description="指値価格（USD）。LIMIT 注文時に必須。",
        gt=0,
        examples=[250.0],
    )
    confirmed: bool = Field(
        default=False,
        description="live モード時の発注確認。true の場合のみ実際に発注される。paper モードでは無視。",
        examples=[False],
    )
    session: Optional[str] = Field(
        default=None,
        description="注文セッション。US株で時間外取引を明示する場合に指定（RTH/ETH/ALL/NONE）。",
        examples=["ETH"],
        pattern="^(RTH|ETH|ALL|NONE)$",
    )
    strategy_name: Optional[str] = Field(
        default=None,
        description="発注元の戦略名。分析ログ用。",
        examples=["VWAPリバージョン (5分足) - 5万円 v2"],
    )
    strategy_type: Optional[str] = Field(
        default=None,
        description="発注元の戦略種別。分析ログ用。",
        examples=["vwap_reversion"],
    )
    signal: Optional[str] = Field(
        default=None,
        description="発注トリガーのシグナル。分析ログ用。",
        examples=["BUY"],
    )
    position_intent: Optional[Literal["open_long", "open_short", "close_long", "cover_short"]] = Field(
        default=None,
        description="建玉意図。ブローカー反映遅延時も分析ログを正しく分類する。",
        examples=["open_long"],
    )

    @model_validator(mode="after")
    def validate_sizing(self) -> "OrderRequest":
        """株数または金額のいずれかが必須。"""
        has_qty = self.qty is not None
        has_notional = (
            self.use_symbol_budget
            or (self.order_notional_usd is not None and self.order_notional_usd > 0)
        )
        if not has_qty and not has_notional:
            raise ValueError("qty または金額指定（order_notional_usd / use_symbol_budget）が必要です")
        return self


class OrderResponse(BaseModel):
    """paper/live 共通の注文レスポンス。"""

    broker_order_id: Optional[str] = Field(default=None, description="moomoo 側の注文 ID。", examples=["ORD-00123456"])
    symbol: str = Field(description="銘柄コード。例: US.AAPL", examples=["US.AAPL"])
    side: str = Field(description="売買方向。BUY または SELL。", examples=["BUY"])
    order_type: str = Field(description="注文種別。MARKET / LIMIT / NORMAL。", examples=["MARKET"])
    qty: float = Field(description="発注した数量（株）。金額指定時は換算後の値。", examples=[10.5])
    limit_price: Optional[Decimal] = Field(default=None, description="指値価格（USD）。LIMIT 注文時に設定。", examples=["250.00"])
    filled_qty: float = Field(default=0, description="約定済み数量。", examples=[5.5])
    filled_price: Optional[Decimal] = Field(default=None, description="約定平均価格（USD）。", examples=["255.50"])
    status: str = Field(description="注文ステータス。PENDING / FILLED / PARTIAL / CANCELED / REJECTED。", examples=["FILLED"])
    message: Optional[str] = Field(default=None, description="補足メッセージ。", examples=["Order filled."])
    confirmation_required: bool = Field(
        default=False,
        description="確認待ち状態か。true の場合、confirmed=true で再リクエストが必要。",
        examples=[False],
    )
    sizing_method: Optional[Literal["qty", "notional_usd", "symbol_budget"]] = Field(
        default=None,
        description="サイズ決定方法。qty=株数指定、notional_usd=金額指定から換算。",
        examples=["notional_usd"],
    )
    order_notional_usd: Optional[float] = Field(
        default=None,
        description="金額指定時の USD 建て注文額。",
        examples=[50.0],
    )
    created_at: Optional[datetime] = Field(default=None, description="注文作成日時（UTC）。")
    updated_at: Optional[datetime] = Field(default=None, description="最終更新日時（UTC）。")

    model_config = ConfigDict(from_attributes=True)


class CancelOrderResponse(BaseModel):
    """注文キャンセルレスポンス。"""

    broker_order_id: str = Field(description="キャンセルされた moomoo 注文 ID。")
    symbol: str = Field(description="注文の銘柄コード。")
    previous_status: str = Field(description="キャンセル前の注文ステータス。", examples=["PENDING"])
    current_status: str = Field(description="キャンセル後の注文ステータス。", examples=["CANCELED"])
    message: str = Field(description="キャンセル結果の補足メッセージ。", examples=["Order canceled."])


# 後方互換エイリアス
PaperOrderRequest = OrderRequest
PaperOrderResponse = OrderResponse
