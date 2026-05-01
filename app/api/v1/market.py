from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, status

from app.core.config import Settings, get_settings
from app.schemas.market import MarketSnapshotResponse
from app.services.broker_service import BrokerService

router = APIRouter(prefix="/market")


@router.get(
    "/snapshots",
    response_model=MarketSnapshotResponse,
    summary="銘柄スナップショット取得",
    description=(
        "moomoo SDK の get_market_snapshot() を使って、指定銘柄の現在値、気配値、出来高などを取得します。"
        "注文送信は行いません。銘柄コードは US.AAPL のように市場プレフィックス付きで指定します。"
    ),
    responses={
        503: {
            "description": "OpenD またはマーケットデータ取得でエラーが発生した場合",
            "content": {
                "application/json": {
                    "example": {
                        "detail": {
                            "status": "error",
                            "symbols": ["US.AAPL"],
                            "rows": [],
                            "message": "OpenD is not reachable.",
                        }
                    }
                }
            },
        }
    },
)
def market_snapshots(
    symbols: Annotated[
        list[str],
        Query(
            description="取得対象の銘柄コード。例: US.AAPL。複数指定する場合は symbols=US.AAPL&symbols=US.MSFT。",
            examples=["US.AAPL", "US.MSFT"],
        ),
    ],
    settings: Settings = Depends(get_settings),
) -> MarketSnapshotResponse:
    """指定銘柄のスナップショットを取得する。

    Swagger では `symbols` に `US.AAPL` を入れて実行できます。複数銘柄を確認したい場合は、
    リクエスト URL 上で `symbols=US.AAPL&symbols=US.MSFT` のように指定します。
    """

    result = BrokerService(settings).get_market_snapshot(symbols)
    if result.status != "ok":
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=result.model_dump())

    return result
