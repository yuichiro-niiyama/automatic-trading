"""損益 API 用のスキーマ。"""

import datetime
from decimal import Decimal

from pydantic import BaseModel, Field


class DailyPnlResponse(BaseModel):
    """日次損益サマリのレスポンス。"""

    date: datetime.date = Field(description="集計日。")
    realized_pl: Decimal = Field(description="実現損益（約定注文から算出）。")
    unrealized_pl: Decimal = Field(description="含み損益（moomooポジション現在値から算出）。")
    total_pl: Decimal = Field(description="合計損益（実現＋含み）。")
    total_trades: int = Field(default=0, description="当日の総取引数。")
    winning_trades: int = Field(default=0, description="当日の勝ちトレード数。")
    total_assets: Decimal | None = Field(default=None, description="moomoo口座の資産総額（accinfo_query.total_assets）。", examples=["[MASKED_PHONE]"])
    account_growth: Decimal | None = Field(default=None, description="損益合計（資産総額 - 基準元本）。moomooベース。", examples=["88.14"])
    realized_pl_account: Decimal | None = Field(default=None, description="実現損益（損益合計 - 評価損益）。moomoo口座ベース。", examples=["71.89"])
    prev_day_assets: Decimal | None = Field(default=None, description="前営業日の資産総額。前日比計算用。", examples=["[MASKED_PHONE]"])
    day_change: Decimal | None = Field(default=None, description="前日比（本日資産総額 - 前日資産総額）。", examples=["151.39"])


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
    realized_pl: Decimal = Field(description="実現損益（約定注文から算出）。")
    unrealized_pl: Decimal = Field(description="含み損益（moomooポジション現在値から算出）。")
    total_pl: Decimal = Field(description="合計損益（実現＋含み）。")
    total_trades: int = Field(description="総取引数。")
    total_wins: int = Field(default=0, description="総勝ち数。")
    win_rate: Decimal = Field(default=Decimal("0"), description="総勝率。")
    total_assets: Decimal | None = Field(default=None, description="moomoo口座の資産総額（accinfo_query.total_assets）。", examples=["[MASKED_PHONE]"])
    account_growth: Decimal | None = Field(default=None, description="損益合計（資産総額 - 基準元本）。moomooベース。", examples=["88.14"])
    realized_pl_account: Decimal | None = Field(default=None, description="実現損益（損益合計 - 評価損益）。moomoo口座ベース。", examples=["71.89"])
    by_symbol: list[SymbolPerformance] = Field(description="銘柄別パフォーマンス。")
    by_strategy: list[dict] = Field(description="戦略別パフォーマンス。")


class PnlRebuildResponse(BaseModel):
    """日次損益再集計の結果。"""

    updated_days: int = Field(description="再集計して更新した日数。", examples=[14])
    from_date: datetime.date | None = Field(default=None, description="再集計対象の開始日。", examples=["2026-05-01"])
    to_date: datetime.date | None = Field(default=None, description="再集計対象の終了日。", examples=["2026-05-14"])
    message: str = Field(description="実行結果メッセージ。", examples=["Daily pnl history rebuilt."])
