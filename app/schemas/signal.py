from pydantic import BaseModel, Field


class SignalResult(BaseModel):
    """売買シグナル評価の結果（一次判定）。"""

    symbol: str = Field(description="評価銘柄。")
    signal: str = Field(description="売買判定。HOLD / BUY / SELL。", examples=["BUY"])
    short_ma: float | None = Field(default=None, description="短期移動平均（SMA戦略用）。")
    long_ma: float | None = Field(default=None, description="長期移動平均（SMA戦略用）。")
    rsi_value: float | None = Field(default=None, description="RSI値（RSI戦略用）。")
    bb_upper: float | None = Field(default=None, description="ボリンジャー上限（BB戦略用）。")
    bb_middle: float | None = Field(default=None, description="ボリンジャー中心線（BB戦略用）。")
    bb_lower: float | None = Field(default=None, description="ボリンジャー下限（BB戦略用）。")
    macd_line: float | None = Field(default=None, description="MACD線（MACD戦略用）。")
    macd_signal: float | None = Field(default=None, description="MACDシグナル線（MACD戦略用）。")
    macd_histogram: float | None = Field(default=None, description="MACDヒストグラム（MACD戦略用）。")
    vwap_value: float | None = Field(default=None, description="当日VWAP（VWAP戦略用）。")
    orb_high: float | None = Field(default=None, description="寄付きレンジ高値（ORB戦略用）。")
    orb_low: float | None = Field(default=None, description="寄付きレンジ安値（ORB戦略用）。")
    ema_value: float | None = Field(default=None, description="EMA値（EMA Pullback戦略用）。")
    score: float | None = Field(
        default=None, ge=0.0, le=1.0,
        description="一次判定の信頼度スコア（0.0-1.0）。同銘柄で複数シグナル発生時の優先度判定に使用。",
    )
    latest_price: float | None = Field(default=None, description="最新価格。")
    strategy_name: str = Field(description="使用した戦略名。")
    message: str = Field(description="補足メッセージ。", examples=["Golden cross detected."])
    filtered_signal: str | None = Field(
        default=None,
        description="共通フィルタでブロックされた元シグナル（BUY/SELL）。分析ログ用。",
    )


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
