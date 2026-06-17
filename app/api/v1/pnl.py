"""損益 API エンドポイント。"""

from typing import Optional, Annotated

from datetime import date

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.core.database import get_db
from app.schemas.pnl import DailyPnlResponse, PnlSummaryResponse, SymbolPerformance
from app.services.pnl.service import PnlService

router = APIRouter(prefix="/pnl")


@router.get(
    "/today",
    response_model=DailyPnlResponse,
    summary="指定日または本日の損益を取得",
    description=(
        "指定日または本日の実現損益、含み損益、合計損益を返します。"
        "取引日は ET 4:00（プレマーケット開始）を区切りとします。"
    ),
)
def get_today_pnl(
    date_param: Annotated[Optional[str], Query(alias="date", description="日付（YYYY-MM-DD）。省略時は本日。", examples=["2026-05-04"], pattern=r"^\d{4}-\d{2}-\d{2}$")] = None,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> DailyPnlResponse:
    """指定日または本日の損益を計算して取得する。"""
    svc = PnlService(db, settings)
    # date クエリ指定時はその日付、省略時は ET 基準の本日損益を返す。
    if date_param:
        target = date.fromisoformat(date_param)
        return svc.compute_for_date(target)
    return svc.get_today()


@router.get(
    "/summary",
    response_model=PnlSummaryResponse,
    summary="期間損益サマリを取得",
    description="指定期間の実現損益・含み損益・銘柄別・戦略別パフォーマンスを返します。",
)
def get_pnl_summary(
    period: Annotated[str, Query(description="集計期間。week / month / all。", examples=["month"], pattern="^(week|month|all)$")] = "all",
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> PnlSummaryResponse:
    """期間別損益サマリとパフォーマンス分析を返す。"""
    return PnlService(db, settings).get_summary(period)


@router.get(
    "/by-symbol",
    response_model=list[SymbolPerformance],
    summary="銘柄別パフォーマンスを取得",
    description="銘柄別の総取引数・勝率・累積損益・平均損益を返します。",
)
def get_pnl_by_symbol(
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> list[SymbolPerformance]:
    """銘柄別パフォーマンスを返す。"""
    return PnlService(db, settings).get_summary("all").by_symbol


