from fastapi import APIRouter

from app.api.v1.analytics import router as analytics_router
from app.api.v1.audit import router as audit_router
from app.api.v1.backtest import router as backtest_router
from app.api.v1.bot import router as bot_router
from app.api.v1.broker import router as broker_router
from app.api.v1.health import router as health_router
from app.api.v1.market import router as market_router
from app.api.v1.pnl import router as pnl_router
from app.api.v1.strategy import router as strategy_router
from app.api.v1.strategy_set import router as strategy_set_router
from app.api.v1.system import router as system_router
from app.api.v1.trading import router as trading_router
from app.api.v1.watchlist import router as watchlist_router

api_router = APIRouter()
api_router.include_router(analytics_router, tags=["analytics"])
api_router.include_router(audit_router, tags=["audit"])
api_router.include_router(backtest_router, tags=["backtest"])
api_router.include_router(bot_router, tags=["bot"])
api_router.include_router(broker_router, tags=["broker"])
api_router.include_router(health_router, tags=["health"])
api_router.include_router(market_router, tags=["market"])
api_router.include_router(pnl_router, tags=["pnl"])
api_router.include_router(strategy_router, tags=["strategies"])
api_router.include_router(strategy_set_router, tags=["strategy-sets"])
api_router.include_router(system_router, tags=["system"])
api_router.include_router(trading_router, tags=["trading"])
api_router.include_router(watchlist_router, tags=["watchlist"])
