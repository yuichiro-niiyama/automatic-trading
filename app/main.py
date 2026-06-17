"""automatic-trading アプリケーションのエントリポイント。

FastAPI インスタンスを生成し、API ルーターを `/api` プレフィックスでマウントする。
取引ループは API（POST /api/bot/start）から手動起動する。
"""

import logging
import os
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.router import api_router
from app.core.logging import setup_logging

setup_logging()

logger = logging.getLogger(__name__)

CORS_ORIGINS = os.getenv(
    "CORS_ORIGINS",
    "http://localhost:3000,http://127.0.0.1:3000,http://localhost:3001,http://127.0.0.1:3001,null",
).split(",")

# Cursor プレビュー等の別オリジン開発環境でも API を参照できるようにする。
LOCAL_AND_CURSOR_ORIGIN_REGEX = r"^https?://(localhost|127\.0\.0\.1)(:\d+)?$|^https://.*\.cursor\.sh$"


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncGenerator[None, None]:
    """アプリケーションのライフサイクル管理。

    起動時に自動開始/終了スケジューラーを起動し、
    停止時に取引ループとスケジューラーを安全終了する。
    """
    from app.core.database import ensure_session_factory
    from app.services.trading.loop import trading_loop

    # スケジューラーは HTTP リクエストを介さずに SessionLocal を使うため、
    # lifespan 起動時点で SessionLocal をエンジンにバインドしておく。
    ensure_session_factory()
    await trading_loop.start_scheduler()
    yield
    await trading_loop.stop()
    await trading_loop.stop_scheduler()


app = FastAPI(
    title="automatic-trading",
    version="0.1.0",
    docs_url="/api/docs",
    redoc_url="/api/redoc",
    openapi_url="/api/openapi.json",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=CORS_ORIGINS,
    allow_origin_regex=LOCAL_AND_CURSOR_ORIGIN_REGEX,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(api_router, prefix="/api")
