"""AuditLog テーブルのデータアクセスを担当するリポジトリ。作成のみ許可。"""

from typing import ClassVar

from sqlalchemy.orm import Session

from app.models.audit_log import AuditLog
from app.repositories.base import BaseRepository


class AuditLogRepository(BaseRepository):
    """AuditLog の CRUD を担当するリポジトリ。更新・削除は提供しない。"""

    _model_class: ClassVar[type] = AuditLog

    def __init__(self, db: Session) -> None:
        super().__init__(db)

    def get_all(self) -> list[AuditLog]:
        """全ログを新しい順に取得する。"""
        return self.db.query(AuditLog).order_by(AuditLog.created_at.desc()).all()

    def get_by_event_type(self, event_type: str, limit: int = 100) -> list[AuditLog]:
        """イベント種別でフィルタして取得する。"""
        return (
            self.db.query(AuditLog)
            .filter(AuditLog.event_type == event_type)
            .order_by(AuditLog.created_at.desc())
            .limit(limit)
            .all()
        )
