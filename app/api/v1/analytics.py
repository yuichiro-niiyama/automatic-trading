"""取引分析 API エンドポイント。"""

from typing import Annotated

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.schemas.analytics import TradeAnalyticsEventResponse, TuningSummaryResponse
from app.services.trade_analytics_service import TradeAnalyticsService

router = APIRouter(prefix="/analytics")


@router.get(
    "/events",
    response_model=list[TradeAnalyticsEventResponse],
    summary="取引分析イベント一覧",
    description="チューニング用に蓄積したイベントを新しい順に返します。",
)
def list_analytics_events(
    event_type: Annotated[str | None, Query(description="イベント種別でフィルタ。")] = None,
    symbol: Annotated[str | None, Query(description="銘柄コードでフィルタ。", examples=["US.SOFI"])] = None,
    strategy_name: Annotated[str | None, Query(description="戦略名でフィルタ。")] = None,
    days: Annotated[int, Query(description="過去N日分。", ge=1, le=365)] = 7,
    limit: Annotated[int, Query(description="取得上限。", ge=1, le=1000)] = 200,
    db: Session = Depends(get_db),
) -> list[TradeAnalyticsEventResponse]:
    """分析イベント一覧を取得する。"""
    events = TradeAnalyticsService(db).get_events(
        event_type=event_type,
        symbol=symbol,
        strategy_name=strategy_name,
        days=days,
        limit=limit,
    )
    return [TradeAnalyticsEventResponse.model_validate(e) for e in events]


@router.get(
    "/tuning-summary",
    response_model=TuningSummaryResponse,
    summary="チューニング集計サマリ",
    description="銘柄・戦略別の損切/利確/シグナル集計と簡易調整提案を返します。",
)
def get_tuning_summary(
    days: Annotated[int, Query(description="集計対象の過去日数。", ge=1, le=365)] = 30,
    db: Session = Depends(get_db),
) -> TuningSummaryResponse:
    """チューニング集計サマリを取得する。"""
    raw = TradeAnalyticsService(db).build_tuning_summary(days=days)
    return TuningSummaryResponse.model_validate(raw)
