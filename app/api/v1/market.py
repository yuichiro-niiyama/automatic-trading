from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, status

from app.core.config import Settings, get_settings
from app.schemas.market import MarketCandlesResponse, MarketSnapshotResponse
from app.services.broker_service import BrokerService
from app.services.moomoo_client import MoomooClient
from app.services.trading_profile import TradingProfile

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

    client = MoomooClient(settings.moomoo_opend_host, settings.moomoo_opend_port)
    profile = TradingProfile.create(client, settings)
    result = BrokerService(client, profile).get_market_snapshot(symbols)
    if result.status != "ok":
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=result.model_dump())

    return result


@router.get(
    "/candles",
    response_model=MarketCandlesResponse,
    summary="ローソク足取得",
    description=(
        "moomoo SDK の request_history_kline() を使ってローソク足を取得します。"
        "銘柄コードは市場プレフィックス付き（例: US.AAPL）で指定します。"
    ),
    responses={
        503: {
            "description": "ローソク足を取得できない場合",
            "content": {
                "application/json": {
                    "example": {
                        "detail": {
                            "status": "error",
                            "symbol": "US.AAPL",
                            "ktype": "K_1M",
                            "count": 100,
                            "rows": [],
                            "message": "request_history_kline failed.",
                        }
                    }
                }
            },
        }
    },
)
def market_candles(
    symbol: Annotated[str, Query(description="取得対象銘柄。例: US.AAPL", examples=["US.AAPL"])],
    ktype: Annotated[
        str,
        Query(
            description="足種別。例: K_1M / K_5M / K_15M / K_60M / K_DAY",
            examples=["K_1M"],
        ),
    ] = "K_1M",
    count: Annotated[int, Query(description="取得件数。1-1000", ge=1, le=1000, examples=[100])] = 100,
    settings: Settings = Depends(get_settings),
) -> MarketCandlesResponse:
    """指定銘柄のローソク足を取得する。"""

    client = MoomooClient(settings.moomoo_opend_host, settings.moomoo_opend_port)
    profile = TradingProfile.create(client, settings)
    result = BrokerService(client, profile).get_market_candles(symbol=symbol, ktype=ktype, count=count)
    if result.status != "ok":
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=result.model_dump())

    return result
