"""監査ログ API エンドポイント。"""

from typing import Optional, Annotated

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.schemas.audit import AuditLogResponse
from app.infrastructure.audit import AuditService

router = APIRouter(prefix="/audit-logs")


@router.get(
    "",
    response_model=list[AuditLogResponse],
    summary="監査ログを取得",
    description="全発注・取消・決済操作の監査ログを新しい順に返します。event_type でフィルタ可能。",
)
def list_audit_logs(
    event_type: Annotated[Optional[str], Query(description="フィルタするイベント種別。")] = None,
    limit: Annotated[int, Query(description="取得上限。", ge=1, le=500)] = 100,
    db: Session = Depends(get_db),
) -> list[AuditLogResponse]:
    """監査ログ一覧を取得する。"""
    # ORM をレスポンススキーマへ変換して返す。
    return [
        AuditLogResponse.model_validate(log)
        for log in AuditService(db).get_logs(event_type=event_type, limit=limit)
    ]
