from sqlalchemy import text
from sqlalchemy.orm import Session

from app.schemas.health import HealthResponse


class HealthService:
    def check(self, db: Session) -> HealthResponse:
        database_status = "ok"
        try:
            db.execute(text("SELECT 1"))
        except Exception:
            database_status = "error"

        return HealthResponse(status="ok", database=database_status)
