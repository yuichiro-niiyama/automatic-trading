"""監査ログサービス。全操作の不変ログを記録する。"""

from typing import Optional

from sqlalchemy.orm import Session

from app.models.audit_log import AuditLog
from app.repositories.audit_log_repository import AuditLogRepository


class AuditService:
    """監査ログの記録と取得を担当するサービス。"""

    def __init__(self, db: Session) -> None:
        self.db = db
        self.repo = AuditLogRepository(db)

    def log(
        self,
        event_type: str,
        entity_type: Optional[str] = None,
        entity_id: Optional[str] = None,
        details: Optional[dict] = None,
    ) -> AuditLog:
        """監査ログを1件記録する。

        Args:
            event_type: イベント種別（ORDER_CREATED, ORDER_FILLED 等）。
            entity_type: 関連エンティティ種別（order, position, bot 等）。
            entity_id: 関連エンティティの ID。
            details: 追加詳細情報。

        Returns:
            作成された AuditLog。
        """
        log_entry = AuditLog(
            event_type=event_type,
            entity_type=entity_type,
            entity_id=entity_id,
            details=details or {},
        )
        return self.repo.create(log_entry)

    def get_logs(self, event_type: Optional[str] = None, limit: int = 100) -> list[AuditLog]:
        """監査ログを取得する。

        Args:
            event_type: フィルタするイベント種別。None の場合は全件。
            limit: 取得上限。

        Returns:
            AuditLog のリスト（新しい順）。
        """
        if event_type:
            # イベント種別で絞り込み取得する。
            return self.repo.get_by_event_type(event_type, limit)
        # 全件取得後に limit で打ち切る。
        return self.repo.get_all()[:limit]
