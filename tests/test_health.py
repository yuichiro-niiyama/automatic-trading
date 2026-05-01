from collections.abc import Generator

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

from app.core.database import get_db
from app.main import app
from app.services.health_service import HealthService

engine = create_engine("sqlite+pysqlite:///:memory:", future=True)
TestingSessionLocal = sessionmaker(bind=engine, autocommit=False, autoflush=False)


def override_get_db() -> Generator[Session, None, None]:
    db = TestingSessionLocal()
    try:
        yield db
    finally:
        db.close()


app.dependency_overrides[get_db] = override_get_db
client = TestClient(app)


def test_health_check() -> None:
    response = client.get("/api/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok", "database": "ok"}


def test_health_service_returns_error_when_database_fails() -> None:
    class FailingSession:
        def execute(self, *_args: object, **_kwargs: object) -> None:
            raise RuntimeError("database unavailable")

    result = HealthService().check(FailingSession())  # type: ignore[arg-type]

    assert result.status == "error"
    assert result.database == "error"
