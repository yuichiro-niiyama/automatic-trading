"""取引分析 API エンドポイント。"""

from typing import Optional, Annotated, Literal

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.core.database import get_db
from app.schemas.analytics import TradeAnalyticsEventResponse, TuningSummaryResponse
from app.services.trade_analytics_service import TradeAnalyticsService, resolve_period_since
from app.services.trading_service import TradingService

router = APIRouter(prefix="/analytics")


@router.get(
    "/events",
    response_model=list[TradeAnalyticsEventResponse],
    summary="取引分析イベント一覧",
    description="チューニング用に蓄積したイベントを新しい順に返します。",
)
def list_analytics_events(
    event_type: Annotated[Optional[str], Query(description="イベント種別でフィルタ。")] = None,
    symbol: Annotated[Optional[str], Query(description="銘柄コードでフィルタ。", examples=["US.SOFI"])] = None,
    strategy_name: Annotated[Optional[str], Query(description="戦略名でフィルタ。")] = None,
    period: Annotated[Optional[Literal["today", "7d", "30d"]], Query(description="集計期間。today=米国取引日。")] = None,
    days: Annotated[int, Query(description="過去N日分（period未指定時）。", ge=1, le=365)] = 7,
    limit: Annotated[int, Query(description="取得上限。", ge=1, le=1000)] = 200,
    db: Session = Depends(get_db),
) -> list[TradeAnalyticsEventResponse]:
    """分析イベント一覧を取得する。"""
    events = TradeAnalyticsService(db).get_events(
        event_type=event_type,
        symbol=symbol,
        strategy_name=strategy_name,
        period=period,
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
    period: Annotated[Optional[Literal["today", "7d", "30d"]], Query(description="集計期間。未指定時は today（米国取引日）。")] = "today",
    days: Annotated[Optional[int], Query(description="period未使用時の過去日数（後方互換）。", ge=1, le=365)] = None,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> TuningSummaryResponse:
    """チューニング集計サマリを取得する。"""
    svc = TradeAnalyticsService(db)
    since, _, _ = resolve_period_since(period, days=days or 30)
    trading = TradingService(db, settings)
    if trading.repair_pending_close_fills(since=since):
        db.commit()
    if svc.repair_missing_entry_fills(since=since):
        db.commit()
    if svc.repair_misclassified_cover_fills(since=since):
        db.commit()
    if svc.repair_session_close_orphans(since=since):
        db.commit()
    raw = svc.build_tuning_summary(period=period, days=days or 30)
    return TuningSummaryResponse.model_validate(raw)
