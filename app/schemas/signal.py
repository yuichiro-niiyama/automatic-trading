from pydantic import BaseModel, Field


class SignalResult(BaseModel):
    """売買シグナル評価の結果（一次判定）。"""

    symbol: str = Field(description="評価銘柄。")
    signal: str = Field(description="売買判定。HOLD / BUY / SELL。", examples=["BUY"])
    short_ma: float | None = Field(default=None, description="短期移動平均。")
    long_ma: float | None = Field(default=None, description="長期移動平均。")
    latest_price: float | None = Field(default=None, description="最新価格。")
    strategy_name: str = Field(description="使用した戦略名。")
    message: str = Field(description="補足メッセージ。", examples=["Golden cross detected."])


class SignalConfidence(SignalResult):
    """一次判定に不確実性スコアとAI推論を加えた拡張レスポンス。"""

    confidence_score: float | None = Field(
        default=None, ge=0.0, le=1.0,
        description="AIが判定したシグナルの信頼度（0.0-1.0）。AI未実装時は null。",
    )
    ai_reasoning: str | None = Field(
        default=None,
        description="AIによる二次判定の根拠。AI未実装時は null。",
    )
    ai_available: bool = Field(
        default=False,
        description="AI二次判定が利用可能かどうか。",
    )
