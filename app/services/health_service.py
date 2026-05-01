from sqlalchemy import text
from sqlalchemy.orm import Session

from app.schemas.health import HealthResponse


class HealthService:
    def check(self, db: Session) -> HealthResponse:
        try:
            db.execute(text("SELECT 1"))
        except Exception:
            return HealthResponse(status="error", database="error")

        return HealthResponse(status="ok", database="ok")
