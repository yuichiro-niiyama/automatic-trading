from fastapi import APIRouter, Depends, HTTPException, status

from app.core.config import Settings, get_settings
from app.schemas.broker import BrokerConnectionResponse, BrokerStatusResponse
from app.services.broker_service import BrokerService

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

    result = BrokerService(settings).check_opend_status()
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

    result = BrokerService(settings).check_sdk_connection()
    if result.status != "ok":
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=result.model_dump())

    return result
