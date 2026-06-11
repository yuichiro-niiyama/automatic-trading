"""システム設定 API 用のリクエスト／レスポンススキーマ。"""

from typing import Optional

from pydantic import BaseModel, Field


class SystemSettingsResponse(BaseModel):
    """システム設定の現在値を返すレスポンス。"""

    trading_mode: str = Field(description="取引モード。paper または live。", examples=["live"])
    security_firm: str = Field(default="", description="証券会社（FUTUINC/FUTUJP等）。空文字の場合は環境変数にフォールバック。", examples=["FUTUJP"])
    market: str = Field(default="", description="取引市場（US/JP等）。空文字の場合は環境変数にフォールバック。", examples=["US"])
    currency: str = Field(default="", description="通貨（USD/JPY等）。空文字の場合は security_firm から自動判定。", examples=["JPY"])
    allowed_order_types: str = Field(default="", description="許可注文種別（カンマ区切り）。空文字の場合は環境変数にフォールバック。", examples=["NORMAL,MARKET"])


class SystemSettingsUpdateRequest(BaseModel):
    """システム設定の更新リクエスト。全フィールド省略可。"""

    trading_mode: Optional[str] = Field(default=None, description="取引モード。paper または live。", examples=["live"], pattern="^(paper|live)$")
    security_firm: Optional[str] = Field(default=None, description="証券会社。", examples=["FUTUJP"])
    market: Optional[str] = Field(default=None, description="取引市場。", examples=["US"])
    currency: Optional[str] = Field(default=None, description="通貨。", examples=["JPY"])
    allowed_order_types: Optional[str] = Field(default=None, description="許可注文種別（カンマ区切り）。", examples=["NORMAL,MARKET"])
    confirmed: bool = Field(
        default=False,
        description="live モードへ切替時の確認。paper→live では true が必須。",
        examples=[False],
    )


class SystemSettingsUpdateResponse(BaseModel):
    """システム設定の更新レスポンス。"""

    message: str = Field(description="更新結果メッセージ。", examples=["System settings updated."])
    trading_mode: str = Field(description="更新後の取引モード。")
    security_firm: str = Field(description="更新後の証券会社。")
    market: str = Field(description="更新後の取引市場。")
    currency: str = Field(description="更新後の通貨。")
    allowed_order_types: str = Field(description="更新後の許可注文種別。")
