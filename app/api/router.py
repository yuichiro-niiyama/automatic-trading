from fastapi import APIRouter

from app.api.v1.broker import router as broker_router
from app.api.v1.health import router as health_router
from app.api.v1.market import router as market_router

api_router = APIRouter()
api_router.include_router(broker_router, tags=["broker"])
api_router.include_router(health_router, tags=["health"])
api_router.include_router(market_router, tags=["market"])
