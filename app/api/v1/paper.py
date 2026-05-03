from typing import Annotated

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.core.database import get_db
from app.schemas.order import PaperOrderRequest, PaperOrderResponse
from app.schemas.position import PaperPositionSummaryResponse
from app.services.paper_trading_service import PaperTradingService

router = APIRouter(prefix="/paper")


@router.post(
    "/orders",
    response_model=PaperOrderResponse,
    status_code=status.HTTP_201_CREATED,
    summary="模擬注文を発行",
    description=(
        "紙取引の注文を受け付け、バリデーションと約定シミュレーションを実行します。"
        "MARKET 注文は即時約定、LIMIT 注文は条件一致時に約定します。"
    ),
)
def place_paper_order(
    body: PaperOrderRequest,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> PaperOrderResponse:
    """模擬注文を発行し、約定判定まで一括実行する。"""
    return PaperTradingService(db, settings).place_order(body)


@router.get(
    "/orders",
    response_model=list[PaperOrderResponse],
    summary="模擬注文一覧を取得",
    description="発行済みの全模擬注文を新しい順に返します。",
)
def list_paper_orders(
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> list[PaperOrderResponse]:
    """模擬注文の一覧を取得する。"""
    return PaperTradingService(db, settings).get_orders()


@router.post(
    "/orders/evaluate",
    response_model=list[PaperOrderResponse],
    summary="未決済注文を再評価",
    description="PENDING 状態の全注文を現在価格で再評価し、条件を満たせば約定させます。",
)
def evaluate_pending_orders(
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> list[PaperOrderResponse]:
    """未決済の指値注文を現在価格で再評価する。"""
    return PaperTradingService(db, settings).evaluate_pending_orders()


@router.get(
    "/positions",
    response_model=PaperPositionSummaryResponse,
    summary="模擬ポジション一覧を取得",
    description="紙取引で保有中の全ポジションと資金サマリを返します。",
)
def list_paper_positions(
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> PaperPositionSummaryResponse:
    """模擬ポジション一覧と資金サマリを取得する。"""
    return PaperTradingService(db, settings).get_positions()
