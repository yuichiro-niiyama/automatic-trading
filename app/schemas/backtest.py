"""バックテスト API 用のスキーマ。"""

from typing import Optional

from pydantic import BaseModel, Field


class BacktestRunRequest(BaseModel):
    """バックテスト実行リクエスト。"""

    symbol: str = Field(description="銘柄コード。", examples=["US.AAPL"])
    strategy_type: str = Field(default="sma_crossover", description="戦略種別。", examples=["sma_crossover"])
    short_window: int = Field(default=5, description="短期 MA 期間。", ge=2, le=200, examples=[5])
    long_window: int = Field(default=20, description="長期 MA 期間。", ge=3, le=500, examples=[20])
    initial_capital: float = Field(default=10000.0, description="初期資金。", gt=0, examples=[10000.0])
    ktype: str = Field(default="K_DAY", description="ローソク足種別。", examples=["K_DAY"])


class BacktestResultResponse(BaseModel):
    """バックテスト結果。"""

    symbol: str
    strategy_type: str
    strategy_params: dict
    start_date: str
    end_date: str
    initial_capital: float
    final_capital: float
    total_return_pct: float = Field(description="総リターン（%）。")
    total_trades: int = Field(description="総取引数。")
    winning_trades: int = Field(description="勝ちトレード数。")
    losing_trades: int = Field(description="負けトレード数。")
    win_rate: float = Field(description="勝率（%）。")
    profit_factor: float = Field(description="プロフィットファクター。")
    max_drawdown_pct: float = Field(description="最大ドローダウン（%）。")
    avg_return_per_trade: float = Field(description="1取引あたり平均リターン。")
    equity_curve: list[dict] = Field(description="エクイティカーブ（サンプリング済み）。")


class BacktestCompareRequest(BaseModel):
    """戦略比較リクエスト。"""

    symbol: str = Field(description="銘柄コード。", examples=["US.AAPL"])
    strategy_type: str = Field(default="sma_crossover", description="戦略種別。")
    short_windows: list[int] = Field(default=[5, 10, 20], description="試行する短期 MA 期間のリスト。")
    long_windows: list[int] = Field(default=[20, 40, 60], description="試行する長期 MA 期間のリスト。")
    ktype: str = Field(default="K_DAY", description="ローソク足種別。")


class BacktestCompareResponse(BaseModel):
    """戦略比較結果。"""

    symbol: str
    ktype: str
    results: list[BacktestResultResponse] = Field(description="比較結果一覧（総リターン降順）。")
