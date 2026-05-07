import uuid

from typing import Annotated

from fastapi import APIRouter, Body, Depends, HTTPException, Path, Query, status
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.core.database import get_db
from app.schemas.order import CancelOrderResponse, PaperOrderRequest, PaperOrderResponse
from app.schemas.position import (
    OrderSyncResponse,
    PaperPositionSummaryResponse,
    PositionAutoTradeToggleRequest,
    PositionAutoTradeToggleResponse,
    PositionSyncResponse,
)
from app.services.paper_trading_service import PaperTradingService
from app.services.risk_service import RiskCheckResult, EmergencyStopResult

router = APIRouter(prefix="/paper")


@router.post(
    "/orders",
    response_model=PaperOrderResponse,
    status_code=status.HTTP_201_CREATED,
    summary="模擬注文を発行",
    description=(
        "紙取引の注文を受け付け、バリデーションと約定シミュレーションを実行します。"
        "MARKET 注文は即時約定、LIMIT 注文は条件一致時に約定します。"
        "緊急停止中または日次損失上限超過時はリジェクトされます。"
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
    description=(
        "発行済みの全模擬注文を新しい順に返します。"
        "デフォルトは moomoo からリアルタイム取得します。"
        "source=local でローカルDBから取得します。"
    ),
)
def list_paper_orders(
    source: Annotated[str, Query(description="データソース。broker（デフォルト、moomoo直接取得）または local。")] = "broker",
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> list[PaperOrderResponse]:
    """模擬注文の一覧を取得する。"""
    return PaperTradingService(db, settings).get_orders(source=source)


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
    description=(
        "保有中の全ポジションと資金サマリを返します。"
        "デフォルトは moomoo から直接取得し、moomooアプリと同一の値を表示します。"
        "source=local でローカルDBから取得します（デバッグ用）。"
    ),
)
def list_paper_positions(
    source: Annotated[str, Query(description="データソース。broker（デフォルト、moomoo直接取得）または local（DB+現在価格）。")] = "broker",
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> PaperPositionSummaryResponse:
    """模擬ポジション一覧と資金サマリを取得する。"""
    return PaperTradingService(db, settings).get_positions(source=source)


@router.patch(
    "/positions/{symbol}/auto-trade",
    response_model=PositionAutoTradeToggleResponse,
    summary="自動売買対象フラグを更新",
    description=(
        "指定銘柄を自動売買対象に含めるかを更新します。"
        "false にすると、取引ループの自動発注および自動損切/利確の対象外になります。"
    ),
)
def set_position_auto_trade(
    symbol: Annotated[str, Path(description="対象銘柄コード。", examples=["US.AAPL"])],
    body: Annotated[
        PositionAutoTradeToggleRequest,
        Body(description="自動売買対象フラグの更新内容。"),
    ],
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> PositionAutoTradeToggleResponse:
    """指定銘柄の自動売買対象フラグを更新する。"""
    return PaperTradingService(db, settings).set_position_auto_trade(
        symbol=symbol,
        enabled=body.auto_trade_enabled,
    )


# ------------------------------------------------------------------
# Risk management endpoints
# ------------------------------------------------------------------


@router.post(
    "/check-risk",
    response_model=RiskCheckResult,
    summary="損切・利確を評価",
    description=(
        "全保有ポジションを現在価格で評価し、損切・利確の閾値に達したものを自動決済します。"
        "BotSetting の stop_loss_pct / take_profit_pct を使用します。"
    ),
)
def check_risk(
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> RiskCheckResult:
    """損切・利確判定を実行する。"""
    return PaperTradingService(db, settings).check_risk()


@router.post(
    "/emergency-stop",
    response_model=EmergencyStopResult,
    summary="緊急停止を実行",
    description=(
        "緊急停止を有効化し、全保有ポジションを成行決済します。"
        "以降の新規注文はリジェクトされます。"
        "`activate=false` で解除します。"
    ),
)
def toggle_emergency_stop(
    reason: Annotated[str, Query(description="停止理由。", examples=["manual trigger"])] = "manual",
    activate: Annotated[bool, Query(description="true で有効化、false で解除。", examples=[True])] = True,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> EmergencyStopResult:
    """緊急停止の有効化／解除を行う。"""
    svc = PaperTradingService(db, settings)
    if activate:
        return svc.activate_emergency_stop(reason)
    return svc.deactivate_emergency_stop()


@router.delete(
    "/orders/{order_id}",
    response_model=CancelOrderResponse,
    summary="注文をキャンセル",
    description=(
        "指定された注文をキャンセルします。"
        "キャンセル可能なのは PENDING または PARTIAL 状態の注文のみです。"
    ),
)
def cancel_order(
    order_id: uuid.UUID,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> CancelOrderResponse:
    """注文をキャンセルする。"""
    try:
        return PaperTradingService(db, settings).cancel_order(order_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@router.post(
    "/close-all-positions",
    summary="全ポジションを決済",
    description=(
        "保有中の全ポジションを成行決済します。市場終了前の手仕舞いに使用します。"
        "reason パラメータで決済理由を指定可能です。"
    ),
)
def close_all_positions(
    reason: Annotated[str, Query(description="決済理由。", examples=["session_close"])] = "session_close",
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict:
    """全保有ポジションを成行決済する。"""
    return PaperTradingService(db, settings).close_all_positions(reason)


@router.post(
    "/sync-positions",
    response_model=PositionSyncResponse,
    summary="同期: ポジションをブローカーと同期",
    description=(
        "moomoo から保有ポジションを取得し、ローカルの paper_positions テーブルを上書きします。"
        "moomoo を正とするため、moomoo に存在しないローカルポジションは削除されます。"
    ),
)
def sync_positions(
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> PositionSyncResponse:
    """ブローカーのポジションでローカルを上書き同期する。"""
    return PaperTradingService(db, settings).sync_positions()


@router.post(
    "/sync-orders",
    response_model=OrderSyncResponse,
    summary="同期: 注文をブローカーと同期",
    description=(
        "moomoo から当日注文を取得し、ローカルの orders テーブルと調整します。"
        "未登録の注文は新規作成し、既存注文はステータス・約定数量を更新します。"
    ),
)
def sync_orders(
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> OrderSyncResponse:
    """ブローカーの注文でローカルを同期する。"""
    return PaperTradingService(db, settings).sync_orders()
