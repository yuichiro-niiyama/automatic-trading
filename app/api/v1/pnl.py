"""損益 API エンドポイント。"""

from typing import Annotated

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.core.database import get_db
from app.schemas.pnl import DailyPnlResponse
from app.services.pnl_service import PnlService

router = APIRouter(prefix="/pnl")


@router.get(
    "/today",
    response_model=DailyPnlResponse,
    summary="本日の損益を取得",
    description="本日の実現損益、含み損益、合計損益を計算して返します。",
)
def get_today_pnl(
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> DailyPnlResponse:
    """本日の損益を計算して取得する。"""
    return PnlService(db, settings).get_today()


@router.get(
    "/history",
    response_model=list[DailyPnlResponse],
    summary="損益履歴を取得",
    description="直近 n 日分の日次損益サマリを返します。",
)
def get_pnl_history(
    days: Annotated[int, Query(description="取得日数。", ge=1, le=365)] = 30,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> list[DailyPnlResponse]:
    """損益履歴を取得する。"""
    return PnlService(db, settings).get_history(days)
