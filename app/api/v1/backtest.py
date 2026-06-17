"""バックテスト API エンドポイント。"""

from fastapi import APIRouter, Depends

from app.core.config import Settings, get_settings
from app.schemas.backtest import (
    BacktestCompareRequest,
    BacktestCompareResponse,
    BacktestResultResponse,
    BacktestRunRequest,
)
from app.services.backtest.service import BacktestRequest, BacktestService

router = APIRouter(prefix="/backtest")


@router.post(
    "/run",
    response_model=BacktestResultResponse,
    summary="バックテストを実行",
    description="過去データに対して戦略のバックテストを実行し、パフォーマンス指標を返します。",
)
def run_backtest(
    body: BacktestRunRequest,
    settings: Settings = Depends(get_settings),
) -> BacktestResultResponse:
    """指定パラメータでバックテストを実行する。"""
    # API リクエストをサービス層の BacktestRequest に変換する。
    req = BacktestRequest(
        symbol=body.symbol,
        strategy_type=body.strategy_type,
        short_window=body.short_window,
        long_window=body.long_window,
        initial_capital=body.initial_capital,
        ktype=body.ktype,
    )
    result = BacktestService(settings).run(req)
    # dataclass をレスポンススキーマへ展開する。
    return BacktestResultResponse(**result.__dict__)


@router.post(
    "/compare",
    response_model=BacktestCompareResponse,
    summary="戦略パラメータを比較",
    description="複数の短期/長期 MA 期間の組み合わせでバックテストを実行し比較します。",
)
def compare_backtests(
    body: BacktestCompareRequest,
    settings: Settings = Depends(get_settings),
) -> BacktestCompareResponse:
    """複数パラメータでバックテスト比較を実行する。"""
    result = BacktestService(settings).compare(
        symbol=body.symbol,
        strategy_type=body.strategy_type,
        short_windows=body.short_windows,
        long_windows=body.long_windows,
        ktype=body.ktype,
    )
    # 比較結果の各 run をレスポンス型へ変換する。
    return BacktestCompareResponse(
        symbol=result.symbol,
        ktype=result.ktype,
        results=[BacktestResultResponse(**r.__dict__) for r in result.results],
    )
