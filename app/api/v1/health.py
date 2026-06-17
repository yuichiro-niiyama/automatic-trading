"""ヘルスチェック API エンドポイント。"""

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.schemas.health import HealthResponse
from app.infrastructure.health import HealthService

router = APIRouter()


@router.get("/health", response_model=HealthResponse)
def health_check(db: Session = Depends(get_db)) -> HealthResponse:
    """API と DB の稼働状態を確認する。

    Docker の healthcheck と Swagger での手動確認の両方から利用します。
    """

    result = HealthService().check(db)
    # DB 接続失敗時は Docker / LB 向けに 503 を返す。
    if result.status != "ok":
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=result.model_dump())

    return result
