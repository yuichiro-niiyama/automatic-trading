"""損益 API 用のスキーマ。"""

import datetime
from decimal import Decimal

from pydantic import BaseModel, Field


class DailyPnlResponse(BaseModel):
    """日次損益サマリのレスポンス。"""

    date: datetime.date = Field(description="集計日。")
    realized_pl: Decimal = Field(description="実現損益。")
    unrealized_pl: Decimal = Field(description="含み損益。")
    total_pl: Decimal = Field(description="合計損益（実現＋含み）。")


class SymbolPerformance(BaseModel):
    """銘柄別パフォーマンス。"""

    symbol: str = Field(description="銘柄コード。", examples=["US.AAPL"])
    total_trades: int = Field(description="総取引数（FILLED 売り注文数）。", examples=[5])
    winning_trades: int = Field(description="勝ちトレード数。", examples=[3])
    losing_trades: int = Field(description="負けトレード数。", examples=[2])
    win_rate: Decimal = Field(description="勝率。", examples=["0.6"])
    total_realized_pl: Decimal = Field(description="累積実現損益。")
    avg_profit_per_trade: Decimal = Field(description="1取引あたり平均損益。")


class PnlSummaryResponse(BaseModel):
    """期間損益サマリのレスポンス。"""

    period: str = Field(description="集計期間。week / month / all。", examples=["month"])
    realized_pl: Decimal = Field(description="実現損益。")
    unrealized_pl: Decimal = Field(description="含み損益。")
    total_pl: Decimal = Field(description="合計損益。")
    total_trades: int = Field(description="総取引数。")
    by_symbol: list[SymbolPerformance] = Field(description="銘柄別パフォーマンス。")
    by_strategy: list[dict] = Field(description="戦略別パフォーマンス。")
