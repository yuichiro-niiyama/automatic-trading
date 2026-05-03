from pydantic import BaseModel, Field


class SignalResult(BaseModel):
    """売買シグナル評価の結果。"""

    symbol: str = Field(description="評価銘柄。")
    signal: str = Field(description="売買判定。HOLD / BUY / SELL。", examples=["BUY"])
    short_ma: float | None = Field(default=None, description="短期移動平均。")
    long_ma: float | None = Field(default=None, description="長期移動平均。")
    latest_price: float | None = Field(default=None, description="最新価格。")
    strategy_name: str = Field(description="使用した戦略名。")
    message: str = Field(description="補足メッセージ。", examples=["Golden cross detected."])
