"""証券会社（moomoo/OpenD）接続・設定確認 API。"""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.core.database import get_db
from app.factories.broker_factory import BrokerFactory
from app.interfaces.broker_gateway import BrokerGateway
from app.schemas.broker import (
    BrokerAccountResponse,
    BrokerCapabilitiesResponse,
    BrokerConnectionResponse,
    BrokerOrderTypesResponse,
    BrokerPermissionsResponse,
    BrokerStatusResponse,
    BrokerTradingInfoResponse,
)

router = APIRouter(prefix="/broker")


def _broker(settings: Settings, db: Session | None = None) -> BrokerGateway:
    """BrokerGateway を生成する。

    Args:
        settings: アプリケーション設定。
        db: SQLAlchemy セッション。指定時は system_settings を反映する。

    Returns:
        BrokerGateway 実装。
    """
    if db is not None:
        return BrokerFactory.create_from_db(db, settings)
    return BrokerFactory.create(settings)


@router.get(
    "/status",
    response_model=BrokerStatusResponse,
    summary="OpenD の TCP 疎通確認",
    description=(
        "OpenD の待受ホスト・ポートに接続できるかだけを確認します。"
        "口座情報の取得や注文送信は行いません。"
    ),
    responses={
        503: {
            "description": "OpenD に接続できない場合",
            "content": {
                "application/json": {
                    "example": {
                        "detail": {
                            "status": "error",
                            "host": "127.0.0.1",
                            "port": 11111,
                            "trading_env": "paper",
                            "market": "US",
                            "message": "OpenD is not reachable: [Errno 61] Connection refused",
                        }
                    }
                }
            },
        }
    },
)
def broker_status(settings: Settings = Depends(get_settings)) -> BrokerStatusResponse:
    """OpenD のポートが到達可能かを確認する。"""
    result = _broker(settings).check_opend_status()
    if result.status != "ok":
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=result.model_dump())

    return result


@router.get(
    "/connection",
    response_model=BrokerConnectionResponse,
    summary="moomoo SDK 経由の OpenD 接続確認",
    description=(
        "moomoo SDK の get_global_state() を呼び出し、OpenD が SDK 経由で利用可能かを確認します。"
        "マーケットデータ・取引サーバへのログイン状態も返します。注文送信は行いません。"
    ),
    responses={
        503: {
            "description": "SDK 経由で OpenD に接続できない場合",
            "content": {
                "application/json": {
                    "example": {
                        "detail": {
                            "status": "error",
                            "host": "127.0.0.1",
                            "port": 11111,
                            "trading_env": "paper",
                            "market": "US",
                            "qot_logined": None,
                            "trd_logined": None,
                            "server_version": None,
                            "program_status": None,
                            "message": "moomoo SDK connection failed: connection timeout",
                            "raw": None,
                        }
                    }
                }
            },
        }
    },
)
def broker_connection(settings: Settings = Depends(get_settings)) -> BrokerConnectionResponse:
    """SDK レベルで OpenD と moomoo 側の接続状態を確認する。"""
    result = _broker(settings).check_sdk_connection()
    if result.status != "ok":
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=result.model_dump())

    return result


@router.get(
    "/account",
    response_model=BrokerAccountResponse,
    summary="口座一覧・資金情報の取得",
    description=(
        "moomoo SDK の get_acc_list() と accinfo_query() を使い、口座一覧と資金情報を取得します。"
        "読み取り専用で、取引パスワードの unlock や注文送信は行いません。"
    ),
    responses={
        503: {
            "description": "口座情報を取得できない場合",
            "content": {
                "application/json": {
                    "example": {
                        "detail": {
                            "status": "error",
                            "trading_env": "paper",
                            "market": "US",
                            "accounts": [],
                            "funds": [],
                            "message": "No trading account is available.",
                        }
                    }
                }
            },
        }
    },
)
def broker_account(settings: Settings = Depends(get_settings), db: Session = Depends(get_db)) -> BrokerAccountResponse:
    """口座一覧、取引権限、資金情報を取得する。"""
    result = _broker(settings, db).get_account_information()
    if result.status != "ok":
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=result.model_dump())

    return result


@router.get(
    "/permissions",
    response_model=BrokerPermissionsResponse,
    summary="口座権限の要約取得",
    description=(
        "moomoo SDK の get_acc_list() を使って口座権限を要約します。"
        "利用可能市場、口座種別、口座件数を確認できます。読み取り専用です。"
    ),
    responses={
        503: {
            "description": "権限情報を取得できない場合",
            "content": {
                "application/json": {
                    "example": {
                        "detail": {
                            "status": "error",
                            "trading_env": "paper",
                            "market": "US",
                            "available_markets": [],
                            "available_acc_types": [],
                            "account_count": 0,
                            "accounts": [],
                            "message": "No trading account is available.",
                        }
                    }
                }
            },
        }
    },
)
def broker_permissions(settings: Settings = Depends(get_settings), db: Session = Depends(get_db)) -> BrokerPermissionsResponse:
    """口座権限の要約情報を取得する。"""
    result = _broker(settings, db).get_permissions()
    if result.status != "ok":
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=result.model_dump())

    return result


@router.get(
    "/capabilities",
    response_model=BrokerCapabilitiesResponse,
    summary="取引権限・市場・注文種別の最終確認",
    description=(
        "口座権限、設定市場の利用可否、許可済み注文種別の利用可否を一括で確認します。"
        "運用前の最終チェック用途として利用する。読み取り専用です。"
    ),
    responses={
        503: {
            "description": "OpenD または SDK 連携の異常で確認できない場合",
            "content": {
                "application/json": {
                    "example": {
                        "detail": {
                            "status": "error",
                            "trading_env": "paper",
                            "configured_market": "US",
                            "available_markets": [],
                            "market_supported": False,
                            "available_acc_types": [],
                            "allowed_order_types": ["NORMAL", "MARKET"],
                            "order_type_checks": [],
                            "message": "get_capabilities failed: timeout while waiting for OpenD response. detail=timed out",
                        }
                    }
                }
            },
        }
    },
)
def broker_capabilities(
    symbol: Annotated[str, Query(description="確認対象銘柄。例: US.AAPL", examples=["US.AAPL"])],
    price: Annotated[float, Query(description="確認時に利用する価格", gt=0, examples=[250.0])] = 250.0,
    settings: Settings = Depends(get_settings),
    db: Session = Depends(get_db),
) -> BrokerCapabilitiesResponse:
    """運用前に必要な権限・市場・注文種別の整合性を一括確認する。"""
    result = _broker(settings, db).get_capabilities(symbol=symbol, price=price)
    if result.status != "ok":
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=result.model_dump())

    return result


@router.get(
    "/trading-info",
    response_model=BrokerTradingInfoResponse,
    summary="取引可能数量の確認",
    description=(
        "moomoo SDK の acctradinginfo_query() を使って、指定銘柄・注文種別・価格での"
        "最大取引可能数量を確認します。読み取り専用です。"
    ),
)
def broker_trading_info(
    symbol: Annotated[str, Query(description="対象銘柄。例: US.AAPL", examples=["US.AAPL"])],
    order_type: Annotated[
        str,
        Query(description="注文種別。例: NORMAL / MARKET", examples=["NORMAL"]),
    ] = "NORMAL",
    price: Annotated[float, Query(description="照会時に利用する価格", gt=0, examples=[250.0])] = 250.0,
    settings: Settings = Depends(get_settings),
    db: Session = Depends(get_db),
) -> BrokerTradingInfoResponse:
    """注文前の取引可能数量を確認する。"""
    result = _broker(settings, db).get_trading_info(symbol=symbol, order_type=order_type, price=price)
    if result.status != "ok":
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=result.model_dump())

    return result


@router.get(
    "/order-types",
    response_model=BrokerOrderTypesResponse,
    summary="注文種別の利用可否確認",
    description=(
        "指定銘柄・価格で acctradinginfo_query() を呼び出し、注文種別ごとの利用可否を確認します。"
        "読み取り専用で注文送信は行いません。"
    ),
)
def broker_order_types(
    symbol: Annotated[str, Query(description="対象銘柄。例: US.AAPL", examples=["US.AAPL"])],
    price: Annotated[float, Query(description="確認時に利用する価格", gt=0, examples=[250.0])] = 250.0,
    order_types: Annotated[
        list[str] | None,
        Query(
            description="確認する注文種別。未指定時は NORMAL と MARKET。",
            examples=["NORMAL", "MARKET"],
        ),
    ] = None,
    settings: Settings = Depends(get_settings),
    db: Session = Depends(get_db),
) -> BrokerOrderTypesResponse:
    """注文種別ごとの利用可否を確認する。"""
    return _broker(settings, db).check_order_types(symbol=symbol, price=price, order_types=order_types)
