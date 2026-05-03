from collections.abc import Generator

from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import get_settings

SessionLocal = sessionmaker(autocommit=False, autoflush=False)
_is_configured = False


def _configure_session_factory() -> None:
    global _is_configured
    settings = get_settings()
    engine = create_engine(settings.database_url, pool_pre_ping=True)
    SessionLocal.configure(bind=engine)
    _is_configured = True


def get_db() -> Generator[Session, None, None]:
    """FastAPI の依存注入用データベースセッションジェネレータ。

    初回呼び出し時にエンジンを設定し、以降はセッションを生成して返す。
    リクエスト終了時に自動でクローズする。

    Yields:
        SQLAlchemy Session オブジェクト。
    """
    if not _is_configured:
        _configure_session_factory()

    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
