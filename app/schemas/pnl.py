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
