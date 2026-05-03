"""automatic-trading アプリケーションのエントリポイント。

FastAPI インスタンスを生成し、API ルーターを `/api` プレフィックスでマウントする。
"""

from fastapi import FastAPI

from app.api.router import api_router
from app.core.logging import setup_logging

setup_logging()

app = FastAPI(
    title="automatic-trading",
    version="0.1.0",
    docs_url="/api/docs",
    redoc_url="/api/redoc",
    openapi_url="/api/openapi.json",
)
app.include_router(api_router, prefix="/api")
