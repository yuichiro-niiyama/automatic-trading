import uuid
from datetime import datetime

from typing import Optional

from pydantic import BaseModel, ConfigDict, Field


# ---------------------------------------------------------------------------
# StrategySet
# ---------------------------------------------------------------------------


class StrategySetCreate(BaseModel):
    """戦略セットの作成リクエスト。"""

    name: str = Field(description="セット名。", examples=["デイトレ大口セット"], max_length=100)
    description: Optional[str] = Field(default=None, description="セットの説明。", examples=["$100万口座向け"], max_length=500)
    enabled: bool = Field(default=False, description="有効フラグ。trueにすると他セットは自動無効化。")


class StrategySetUpdate(BaseModel):
    """戦略セットの部分更新リクエスト。"""

    name: Optional[str] = Field(default=None, max_length=100)
    description: Optional[str] = Field(default=None, max_length=500)
    enabled: Optional[bool] = Field(default=None, description="有効フラグ。")


class StrategySetResponse(BaseModel):
    """戦略セットの一覧用レスポンス。"""

    id: uuid.UUID
    name: str
    description: Optional[str]
    enabled: bool
    created_at: datetime
    updated_at: datetime
    strategy_count: int = Field(default=0, description="紐づく戦略の数。")
    symbol_count: int = Field(default=0, description="紐づく銘柄の数。")

    model_config = ConfigDict(from_attributes=True)


# ---------------------------------------------------------------------------
# StrategySetStrategy
# ---------------------------------------------------------------------------


class StrategySetStrategyCreate(BaseModel):
    """セットに戦略を紐づけるリクエスト。マスタの StrategyConfig をID指定。"""

    strategy_config_id: uuid.UUID = Field(description="紐づける戦略設定のID。")


class StrategySetStrategyUpdate(BaseModel):
    """セット内の戦略紐づけを更新するリクエスト。"""

    enabled: Optional[bool] = Field(default=None)


class StrategySetStrategyResponse(BaseModel):
    """セット内の戦略紐づけのレスポンス。"""

    id: uuid.UUID
    strategy_set_id: uuid.UUID
    strategy_config_id: uuid.UUID
    enabled: bool
    strategy_name: str = Field(default="", description="JOIN取得した戦略名。")
    strategy_type: str = Field(default="", description="JOIN取得した戦略種別。")


# ---------------------------------------------------------------------------
# StrategySetSymbol
# ---------------------------------------------------------------------------


class StrategySetSymbolCreate(BaseModel):
    """セットに監視銘柄を紐づけるリクエスト。マスタの WatchlistItem をID指定。"""

    watchlist_item_id: uuid.UUID = Field(description="紐づける監視銘柄のID。")


class StrategySetSymbolResponse(BaseModel):
    """セット内の監視銘柄のレスポンス。"""

    id: uuid.UUID
    strategy_set_id: uuid.UUID
    watchlist_item_id: uuid.UUID
    enabled: bool
    symbol: str = Field(default="", description="JOIN取得した銘柄コード。")
    name: str = Field(default="", description="JOIN取得した銘柄名。")
    market: str = Field(default="US", description="JOIN取得した市場。")


# ---------------------------------------------------------------------------
# Detail
# ---------------------------------------------------------------------------


class StrategySetDetailResponse(BaseModel):
    """戦略セットの詳細レスポンス（戦略・銘柄を含む）。"""

    id: uuid.UUID
    name: str
    description: Optional[str]
    enabled: bool
    created_at: datetime
    updated_at: datetime
    strategies: list[StrategySetStrategyResponse]
    symbols: list[StrategySetSymbolResponse]

    model_config = ConfigDict(from_attributes=True)
