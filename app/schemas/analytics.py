"""取引分析 API 用スキーマ。"""

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

from typing import Optional

from pydantic import BaseModel, ConfigDict, Field


class TradeAnalyticsEventResponse(BaseModel):
    """取引分析イベントのレスポンス。"""

    id: uuid.UUID
    event_type: str = Field(description="イベント種別。", examples=["SIGNAL_BUY"])
    symbol: Optional[str] = Field(default=None, description="銘柄コード。", examples=["US.SOFI"])
    strategy_name: Optional[str] = Field(default=None, description="戦略名。")
    strategy_type: Optional[str] = Field(default=None, description="戦略種別。", examples=["vwap_reversion"])
    signal: Optional[str] = Field(default=None, description="シグナル方向。", examples=["BUY"])
    side: Optional[str] = Field(default=None, description="注文方向。", examples=["BUY"])
    qty: Optional[Decimal] = None
    price: Optional[Decimal] = None
    change_pct: Optional[Decimal] = None
    score: Optional[Decimal] = None
    trading_mode: Optional[str] = None
    broker_order_id: Optional[str] = None
    message: Optional[str] = None
    details: Optional[dict[str, Any]] = None
    created_at: datetime

    model_config = ConfigDict(from_attributes=True)


class SymbolTuningScore(BaseModel):
    """銘柄別チューニングスコア。"""

    symbol: str
    stop_loss: int = 0
    take_profit: int = 0
    session_close: int = 0
    strategy_exit: int = 0
    total_exits: int = 0
    matched_round_trips: int = 0
    open_round_trips: int = 0
    tp_rate_pct: Optional[float] = None
    signals: int = 0
    entries: int = 0
    entries_filled: int = 0
    long_entries: int = 0
    short_entries: int = 0
    orders: int = 0
    orders_filled: int = 0
    recommendation: str = Field(description="keep_watch / keep_priority / consider_remove / keep")


class StrategyTuningScore(BaseModel):
    """戦略別チューニングスコア。"""

    strategy_name: str
    stop_loss: int = 0
    take_profit: int = 0
    session_close: int = 0
    strategy_exit: int = 0
    total_exits: int = 0
    tp_rate_pct: Optional[float] = None
    signals: int = 0
    entries: int = 0
    entries_filled: int = 0
    long_entries: int = 0
    short_entries: int = 0
    orders: int = 0
    orders_filled: int = 0
    recommendation: str = Field(description="keep_watch / keep_priority / tighten_filters / keep")


class DirectionSummary(BaseModel):
    """ロング/ショート別サマリ。"""

    direction: str
    label: str
    entries: int = 0
    matched_round_trips: int = 0
    open_round_trips: int = 0
    stop_loss: int = 0
    take_profit: int = 0
    session_close: int = 0
    total_exits: int = 0
    risk_exits: int = 0
    win_rate_pct: Optional[float] = None


class UnmatchedEntryRow(BaseModel):
    """決済イベントが突合できなかったエントリー。"""

    direction: str = "long"
    direction_label: str = "ロング"
    symbol: str
    entry_at: str
    entry_broker_order_id: Optional[str] = Field(
        default=None,
        description="建玉注文の broker_order_id（ロットID）。",
    )
    strategy_name: Optional[str] = None
    qty: Optional[float] = None
    status: str = "exit_not_recorded"
    explanation: str


class MatchedRoundTripRow(BaseModel):
    """エントリーと決済が突合できた1サイクル。"""

    direction: str = "long"
    direction_label: str = "ロング"
    symbol: str
    entry_at: str
    exit_at: str
    entry_strategy: Optional[str] = None
    exit_kind: str
    exit_event_type: str
    qty: Optional[float] = None


class TuningTotals(BaseModel):
    """期間全体の決済・注文サマリ。"""

    entries: int = 0
    entries_filled: int = 0
    long_entries: int = 0
    short_entries: int = 0
    stop_loss: int = 0
    take_profit: int = 0
    session_close: int = 0
    total_exits: int = 0
    risk_exits: int = Field(default=0, description="損切+利確（利確率の分母）。")
    win_rate_pct: Optional[float] = Field(default=None, description="利確率（%）。損切+利確のみ。")
    matched_round_trips: int = Field(default=0, description="エントリーと決済が突合できた回数。")
    open_round_trips: int = Field(
        default=0,
        description="決済イベントが記録されていないエントリー回数（保有中とは限らない）。",
    )
    orders: int = 0
    orders_filled: int = 0


class SessionCloseRow(BaseModel):
    """終場決済1件。"""

    symbol: Optional[str] = None
    side: Optional[str] = None
    qty: Optional[float] = None
    entry_strategy: Optional[str] = None
    created_at: str
    message: Optional[str] = None


class LedgerRow(BaseModel):
    """取引台帳1行。"""

    at: str
    kind: str
    event_type: str
    symbol: Optional[str] = None
    side: Optional[str] = None
    position_side: Optional[str] = None
    action: Optional[str] = None
    qty: Optional[float] = None
    strategy_name: Optional[str] = None
    message: Optional[str] = None


class TuningSummaryResponse(BaseModel):
    """チューニング集計サマリ。"""

    period: str
    period_label: str
    days: Optional[int] = None
    since: str
    total_events: int
    totals: TuningTotals
    by_direction: list[DirectionSummary] = Field(default_factory=list)
    ledger: list[LedgerRow]
    matched_round_trips: list[MatchedRoundTripRow] = Field(default_factory=list)
    unmatched_entries: list[UnmatchedEntryRow] = Field(default_factory=list)
    session_closes: list[SessionCloseRow]
    by_symbol: list[SymbolTuningScore]
    by_strategy: list[StrategyTuningScore]
    notes: list[str]
