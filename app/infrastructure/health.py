"""ヘルスチェックサービス。"""

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.schemas.health import HealthResponse


class HealthService:
    """アプリケーションのヘルスチェックを担当するサービス。"""

    def check(self, db: Session) -> HealthResponse:
        """DB に `SELECT 1` を投げて接続状態を確認する。

        Args:
            db: SQLAlchemy セッション。

        Returns:
            接続状態を示す HealthResponse（status="ok" または "error"）。
        """

        try:
            db.execute(text("SELECT 1"))
        except Exception:
            return HealthResponse(status="error", database="error")

        return HealthResponse(status="ok", database="ok")
