from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.core.database import get_db
from app.repositories.system_setting_repository import SystemSettingRepository
from app.schemas.broker import (
    BrokerAccountResponse,
    BrokerCapabilitiesResponse,
    BrokerConnectionResponse,
    BrokerExecutionsResponse,
    BrokerOrderTypesResponse,
    BrokerOrdersResponse,
    BrokerPermissionsResponse,
    BrokerPositionsResponse,
    BrokerStatusResponse,
    BrokerTradingInfoResponse,
)
from app.services.broker_service import BrokerService
from app.services.moomoo_client import MoomooClient
from app.services.trading_profile import TradingProfile

router = APIRouter(prefix="/broker")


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
    """OpenD のポートが到達可能かを確認する。

    SDK を使わない軽量な疎通確認です。OpenD が起動しているか、接続先 host/port が
    正しいかを Swagger から素早く確認する用途で使います。
    """

    client = MoomooClient(settings.moomoo_opend_host, settings.moomoo_opend_port)
    profile = TradingProfile.create(client, settings)
    result = BrokerService(client, profile).check_opend_status()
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

    client = MoomooClient(settings.moomoo_opend_host, settings.moomoo_opend_port)
    profile = TradingProfile.create(client, settings)
    result = BrokerService(client, profile).check_sdk_connection()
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
    """口座一覧、取引権限、資金情報を取得する。

    Swagger から現在の OpenD ログイン状態と、US 口座の見え方を確認するために使います。
    system_setting.trading_mode が "live" の場合は本番口座情報を返します。
    """
    system_setting = SystemSettingRepository(db).get_latest()
    client = MoomooClient(settings.moomoo_opend_host, settings.moomoo_opend_port)
    profile = TradingProfile.create(client, settings, db_system=system_setting)
    result = BrokerService(client, profile).get_account_information()
    if result.status != "ok":
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=result.model_dump())

    return result


@router.get(
    "/positions",
    response_model=BrokerPositionsResponse,
    summary="保有ポジション一覧の取得",
    description=(
        "moomoo SDK の position_list_query() を使い、現在の保有ポジションを取得します。"
        "読み取り専用で、注文送信やポジション変更は行いません。"
    ),
    responses={
        503: {
            "description": "ポジション一覧を取得できない場合",
            "content": {
                "application/json": {
                    "example": {
                        "detail": {
                            "status": "error",
                            "trading_env": "paper",
                            "market": "US",
                            "positions": [],
                            "message": "position_list_query failed.",
                        }
                    }
                }
            },
        }
    },
)
def broker_positions(settings: Settings = Depends(get_settings), db: Session = Depends(get_db)) -> BrokerPositionsResponse:
    """保有ポジション一覧を取得する。"""
    system_setting = SystemSettingRepository(db).get_latest()
    client = MoomooClient(settings.moomoo_opend_host, settings.moomoo_opend_port)
    profile = TradingProfile.create(client, settings, db_system=system_setting)
    result = BrokerService(client, profile).get_positions()
    if result.status != "ok":
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=result.model_dump())

    return result


@router.get(
    "/orders",
    response_model=BrokerOrdersResponse,
    summary="注文一覧の取得",
    description=(
        "moomoo SDK の order_list_query() または history_order_list_query() を使い、注文一覧を取得します。"
        "読み取り専用で、注文作成・変更・キャンセルは行いません。"
    ),
    responses={
        503: {
            "description": "注文一覧を取得できない場合",
            "content": {
                "application/json": {
                    "example": {
                        "detail": {
                            "status": "error",
                            "trading_env": "paper",
                            "market": "US",
                            "history": False,
                            "orders": [],
                            "message": "order_list_query failed.",
                        }
                    }
                }
            },
        }
    },
)
def broker_orders(
    history: Annotated[
        bool,
        Query(
            description="false の場合は当日注文、true の場合は履歴注文を取得します。",
            examples=[False],
        ),
    ] = False,
    start_date: Annotated[
        str | None,
        Query(
            description="履歴取得の開始日（YYYY-MM-DD形式）。未指定時は30日前。",
            examples=["[MASKED_PHONE]"],
        ),
    ] = None,
    end_date: Annotated[
        str | None,
        Query(
            description="履歴取得の終了日（YYYY-MM-DD形式）。未指定時は本日。",
            examples=["[MASKED_PHONE]"],
        ),
    ] = None,
    settings: Settings = Depends(get_settings),
    db: Session = Depends(get_db),
) -> BrokerOrdersResponse:
    """注文一覧を取得する。

    Swagger ではまず `history=false` で当日注文を確認し、必要に応じて `history=true` で
    履歴注文を確認します。履歴注文時は start_date / end_date で範囲指定可能です。
    """
    system_setting = SystemSettingRepository(db).get_latest()
    client = MoomooClient(settings.moomoo_opend_host, settings.moomoo_opend_port)
    profile = TradingProfile.create(client, settings, db_system=system_setting)
    result = BrokerService(client, profile).get_orders(history=history, start_date=start_date, end_date=end_date)
    if result.status != "ok":
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=result.model_dump())

    return result


@router.get(
    "/executions",
    response_model=BrokerExecutionsResponse,
    summary="約定一覧の取得",
    description=(
        "moomoo SDK の deal_list_query() または history_deal_list_query() を使い、約定一覧を取得します。"
        "読み取り専用で、注文送信やポジション変更は行いません。"
    ),
    responses={
        503: {
            "description": "約定一覧を取得できない場合",
            "content": {
                "application/json": {
                    "example": {
                        "detail": {
                            "status": "error",
                            "trading_env": "paper",
                            "market": "US",
                            "history": False,
                            "executions": [],
                            "message": "deal_list_query failed.",
                        }
                    }
                }
            },
        }
    },
)
def broker_executions(
    history: Annotated[
        bool,
        Query(
            description="false の場合は当日約定、true の場合は履歴約定を取得します。",
            examples=[False],
        ),
    ] = False,
    start_date: Annotated[
        str | None,
        Query(
            description="履歴取得の開始日（YYYY-MM-DD形式）。未指定時は30日前。",
            examples=["[MASKED_PHONE]"],
        ),
    ] = None,
    end_date: Annotated[
        str | None,
        Query(
            description="履歴取得の終了日（YYYY-MM-DD形式）。未指定時は本日。",
            examples=["[MASKED_PHONE]"],
        ),
    ] = None,
    settings: Settings = Depends(get_settings),
    db: Session = Depends(get_db),
) -> BrokerExecutionsResponse:
    """約定一覧を取得する。履歴約定時は start_date / end_date で範囲指定可能です。"""
    system_setting = SystemSettingRepository(db).get_latest()
    client = MoomooClient(settings.moomoo_opend_host, settings.moomoo_opend_port)
    profile = TradingProfile.create(client, settings, db_system=system_setting)
    result = BrokerService(client, profile).get_executions(history=history, start_date=start_date, end_date=end_date)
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
    system_setting = SystemSettingRepository(db).get_latest()
    client = MoomooClient(settings.moomoo_opend_host, settings.moomoo_opend_port)
    profile = TradingProfile.create(client, settings, db_system=system_setting)
    result = BrokerService(client, profile).get_permissions()
    if result.status != "ok":
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=result.model_dump())

    return result


@router.get(
    "/capabilities",
    response_model=BrokerCapabilitiesResponse,
    summary="取引権限・市場・注文種別の最終確認",
    description=(
        "口座権限、設定市場の利用可否、許可済み注文種別の利用可否を一括で確認します。"
        "Phase2 の最終確認用 API で、読み取り専用です。"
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
    system_setting = SystemSettingRepository(db).get_latest()
    client = MoomooClient(settings.moomoo_opend_host, settings.moomoo_opend_port)
    profile = TradingProfile.create(client, settings, db_system=system_setting)
    result = BrokerService(client, profile).get_capabilities(symbol=symbol, price=price)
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
    system_setting = SystemSettingRepository(db).get_latest()
    client = MoomooClient(settings.moomoo_opend_host, settings.moomoo_opend_port)
    profile = TradingProfile.create(client, settings, db_system=system_setting)
    result = BrokerService(client, profile).get_trading_info(symbol=symbol, order_type=order_type, price=price)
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
    system_setting = SystemSettingRepository(db).get_latest()
    client = MoomooClient(settings.moomoo_opend_host, settings.moomoo_opend_port)
    profile = TradingProfile.create(client, settings, db_system=system_setting)
    return BrokerService(client, profile).check_order_types(symbol=symbol, price=price, order_types=order_types)
