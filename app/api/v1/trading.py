"""取引 API エンドポイント（paper/live 共通。注文・ポジションは moomoo を正とする）。"""

from datetime import date
from typing import Optional, Annotated

from fastapi import APIRouter, Body, Depends, HTTPException, Path, Query, status
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.core.database import get_db
from app.schemas.broker import BrokerExecutionsResponse
from app.schemas.order import CancelOrderResponse, OrderRequest, OrderResponse
from app.schemas.position import (
    PaperPositionSummaryResponse,
    PositionAutoTradeToggleRequest,
    PositionAutoTradeToggleResponse,
    PositionSyncResponse,
)
from app.services.trading.risk import EmergencyStopResult, RiskCheckResult
from app.services.trading.service import TradingService

router = APIRouter(prefix="/trading")


def _parse_date(value: Optional[str]) -> Optional[date]:
    """YYYY-MM-DD 文字列を date に変換する。"""
    if not value:
        return None
    return date.fromisoformat(value)


@router.post(
    "/orders",
    response_model=OrderResponse,
    status_code=status.HTTP_201_CREATED,
    summary="注文を発行",
    description=(
        "paper/live 共通の注文 API。moomoo へ発注し、ステータスを broker から取得します。"
        "live モードでは confirmed=true が必須です。"
        "緊急停止中または日次損失上限超過時はリジェクトされます。"
    ),
)
def place_order(
    body: OrderRequest,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> OrderResponse:
    """注文を発行する。"""
    return TradingService(db, settings).place_order(body)


@router.get(
    "/orders",
    response_model=list[OrderResponse],
    summary="注文一覧を取得",
    description=(
        "moomoo から注文一覧を取得します。"
        "history=true で履歴注文、open_only=true で未決済のみ返します。"
    ),
)
def list_orders(
    history: Annotated[
        bool,
        Query(description="false=当日注文、true=履歴注文。", examples=[False]),
    ] = False,
    start_date: Annotated[
        Optional[str],
        Query(description="履歴取得の開始日（YYYY-MM-DD）。", examples=["2026-05-01"]),
    ] = None,
    end_date: Annotated[
        Optional[str],
        Query(description="履歴取得の終了日（YYYY-MM-DD）。", examples=["2026-05-20"]),
    ] = None,
    open_only: Annotated[
        bool,
        Query(description="true の場合、PENDING/PARTIAL のみ返す。", examples=[False]),
    ] = False,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> list[OrderResponse]:
    """注文一覧を moomoo から取得する。"""
    return TradingService(db, settings).get_orders(
        history=history,
        start_date=_parse_date(start_date),
        end_date=_parse_date(end_date),
        open_only=open_only,
    )


@router.delete(
    "/orders/{broker_order_id}",
    response_model=CancelOrderResponse,
    summary="注文をキャンセル",
    description=(
        "moomoo の broker_order_id を指定して注文をキャンセルします。"
        "キャンセル可能なのは PENDING または PARTIAL 状態の注文のみです。"
    ),
)
def cancel_order(
    broker_order_id: Annotated[str, Path(description="moomoo 注文 ID。", examples=["ORD-00123456"])],
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> CancelOrderResponse:
    """注文をキャンセルする。"""
    try:
        return TradingService(db, settings).cancel_order(broker_order_id)
    except ValueError as exc:
        # 注文未存在は 404 として返す。
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get(
    "/positions",
    response_model=PaperPositionSummaryResponse,
    summary="ポジション一覧を取得",
    description=(
        "moomoo から保有ポジションと資金サマリを取得します。"
        "auto_trade フラグは DB 設定をマージします。"
    ),
)
def list_positions(
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> PaperPositionSummaryResponse:
    """ポジション一覧を moomoo から取得する。"""
    return TradingService(db, settings).get_positions()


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
    return TradingService(db, settings).set_position_auto_trade(
        symbol=symbol,
        enabled=body.auto_trade_enabled,
    )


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
    return TradingService(db, settings).check_risk()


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
    svc = TradingService(db, settings)
    # activate フラグで有効化と解除を切り替える。
    if activate:
        return svc.activate_emergency_stop(reason)
    return svc.deactivate_emergency_stop()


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
    return TradingService(db, settings).close_all_positions(reason)


@router.post(
    "/sync-positions",
    response_model=PositionSyncResponse,
    summary="auto_trade フラグ行を確保",
    description=(
        "moomoo 保有銘柄に対応する auto_trade フラグ行を DB に確保します。"
        "ポジション数量は moomoo を正とします。"
    ),
)
def sync_positions(
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> PositionSyncResponse:
    """broker 銘柄の auto_trade フラグ行を確保する。"""
    return TradingService(db, settings).sync_positions()


@router.get(
    "/executions",
    response_model=BrokerExecutionsResponse,
    summary="約定一覧を取得",
    description=(
        "moomoo から当日約定または履歴約定を取得します。"
        "読み取り専用で、注文送信やポジション変更は行いません。"
    ),
)
def list_executions(
    history: Annotated[
        bool,
        Query(description="false=当日約定、true=履歴約定。", examples=[False]),
    ] = False,
    start_date: Annotated[
        Optional[str],
        Query(description="履歴取得の開始日（YYYY-MM-DD）。", examples=["2026-05-01"]),
    ] = None,
    end_date: Annotated[
        Optional[str],
        Query(description="履歴取得の終了日（YYYY-MM-DD）。", examples=["2026-05-20"]),
    ] = None,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> BrokerExecutionsResponse:
    """約定一覧を moomoo から取得する。"""
    result = TradingService(db, settings).get_executions(
        history=history,
        start_date=_parse_date(start_date),
        end_date=_parse_date(end_date),
    )
    # broker 取得失敗時は詳細を 503 で返す。
    if result.status != "ok":
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=result.model_dump())
    return result
