"""取引分析 API 用スキーマ。"""

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class TradeAnalyticsEventResponse(BaseModel):
    """取引分析イベントのレスポンス。"""

    id: uuid.UUID
    event_type: str = Field(description="イベント種別。", examples=["SIGNAL_BUY"])
    symbol: str | None = Field(default=None, description="銘柄コード。", examples=["US.SOFI"])
    strategy_name: str | None = Field(default=None, description="戦略名。")
    strategy_type: str | None = Field(default=None, description="戦略種別。", examples=["vwap_reversion"])
    signal: str | None = Field(default=None, description="シグナル方向。", examples=["BUY"])
    side: str | None = Field(default=None, description="注文方向。", examples=["BUY"])
    qty: Decimal | None = None
    price: Decimal | None = None
    change_pct: Decimal | None = None
    score: Decimal | None = None
    trading_mode: str | None = None
    broker_order_id: str | None = None
    message: str | None = None
    details: dict[str, Any] | None = None
    created_at: datetime

    model_config = ConfigDict(from_attributes=True)


class SymbolTuningScore(BaseModel):
    """銘柄別チューニングスコア。"""

    symbol: str
    stop_loss: int = 0
    take_profit: int = 0
    session_close: int = 0
    total_exits: int = 0
    tp_rate_pct: float | None = None
    signals: int = 0
    entries: int = 0
    entries_filled: int = 0
    orders: int = 0
    orders_filled: int = 0
    recommendation: str = Field(description="keep_watch / keep_priority / consider_remove / keep")


class StrategyTuningScore(BaseModel):
    """戦略別チューニングスコア。"""

    strategy_name: str
    stop_loss: int = 0
    take_profit: int = 0
    session_close: int = 0
    total_exits: int = 0
    tp_rate_pct: float | None = None
    signals: int = 0
    entries: int = 0
    entries_filled: int = 0
    orders: int = 0
    orders_filled: int = 0
    recommendation: str = Field(description="keep_watch / keep_priority / tighten_filters / keep")


class TuningTotals(BaseModel):
    """期間全体の決済・注文サマリ。"""

    entries: int = 0
    entries_filled: int = 0
    stop_loss: int = 0
    take_profit: int = 0
    session_close: int = 0
    total_exits: int = 0
    orders: int = 0
    orders_filled: int = 0


class SessionCloseRow(BaseModel):
    """終場決済1件。"""

    symbol: str | None = None
    side: str | None = None
    qty: float | None = None
    entry_strategy: str | None = None
    created_at: str
    message: str | None = None


class LedgerRow(BaseModel):
    """取引台帳1行。"""

    at: str
    kind: str
    event_type: str
    symbol: str | None = None
    side: str | None = None
    qty: float | None = None
    strategy_name: str | None = None
    message: str | None = None


class TuningSummaryResponse(BaseModel):
    """チューニング集計サマリ。"""

    period: str
    period_label: str
    days: int | None = None
    since: str
    total_events: int
    totals: TuningTotals
    ledger: list[LedgerRow]
    session_closes: list[SessionCloseRow]
    by_symbol: list[SymbolTuningScore]
    by_strategy: list[StrategyTuningScore]
    notes: list[str]
