from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.core.database import get_db
from app.repositories.strategy_config_repository import StrategyConfigRepository
from app.schemas.signal import SignalConfidence, SignalResult
from app.services.signal_service import PassThroughJudge, SignalService

router = APIRouter(prefix="/signals")


@router.get(
    "/evaluate",
    response_model=SignalConfidence,
    summary="売買シグナルを評価（信頼度スコア付き）",
    description=(
        "指定銘柄に対して有効な `sma_crossover` 戦略を適用し、一次判定（SMAクロスオーバー）と"
        "二次判定（AI信頼度スコア）の結果を返します。"
        "AI未実装時は confidence_score=null, ai_available=false で返ります。"
    ),
)
def evaluate_signal(
    symbol: Annotated[
        str,
        Query(description="対象銘柄コード。市場プレフィックス付きで指定。", examples=["US.AAPL"]),
    ],
    strategy_type: Annotated[
        str,
        Query(description="戦略種別。初版は sma_crossover のみ。", examples=["sma_crossover"]),
    ] = "sma_crossover",
    ktype: Annotated[
        str,
        Query(description="ローソク足種別。", examples=["K_DAY"]),
    ] = "K_DAY",
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> SignalConfidence:
    """一次判定→二次判定のパイプラインを通して売買シグナルを評価する。"""

    if strategy_type != "sma_crossover":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Unsupported strategy type: {strategy_type}",
        )

    configs = StrategyConfigRepository(db).get_by_type(strategy_type)
    enabled = [c for c in configs if c.enabled]
    if not enabled:
        return PassThroughJudge().judge(SignalResult(
            symbol=symbol,
            signal="HOLD",
            strategy_name="none",
            message="No enabled strategy found.",
        ))

    cfg = enabled[0]
    short_window = cfg.parameters.get("short_window", 5)
    long_window = cfg.parameters.get("long_window", 20)

    return SignalService(settings).evaluate_with_confidence(
        symbol=symbol,
        strategy_name=cfg.name,
        short_window=short_window,
        long_window=long_window,
        ktype=ktype,
    )
