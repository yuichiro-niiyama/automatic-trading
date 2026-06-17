from collections.abc import Generator

from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import get_settings

SessionLocal = sessionmaker(autocommit=False, autoflush=False)
_is_configured = False


def _configure_session_factory() -> None:
    """SessionLocal に DB エンジンをバインドする（初回のみ実行）。

    get_settings() から database_url を取得し、pool_pre_ping 付きエンジンを生成する。
    """
    global _is_configured
    # 初回のみエンジン生成（以降は同一 SessionLocal を再利用）
    settings = get_settings()
    engine = create_engine(settings.database_url, pool_pre_ping=True)
    SessionLocal.configure(bind=engine)
    _is_configured = True


def ensure_session_factory() -> None:
    """SessionLocal が DB エンジンにバインド済みであることを保証する。

    HTTP リクエスト経由でない呼び出し元（lifespan や background task）から
    安全に SessionLocal() を生成できるようにする。
    """
    if not _is_configured:
        _configure_session_factory()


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
        # リクエスト終了時に必ずセッションを閉じる（接続リーク防止）
        db.close()
