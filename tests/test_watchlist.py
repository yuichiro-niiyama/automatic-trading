from collections.abc import Generator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, delete
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.database import get_db
from app.main import app
from app.models.watchlist_item import WatchlistItem
from app.repositories.watchlist_repository import WatchlistRepository

engine = create_engine(
    "sqlite+pysqlite:///:memory:",
    future=True,
    poolclass=StaticPool,
    connect_args={"check_same_thread": False},
)
TestingSessionLocal = sessionmaker(bind=engine, autocommit=False, autoflush=False)

WatchlistItem.__table__.create(bind=engine, checkfirst=True)


def override_get_db() -> Generator[Session, None, None]:
    db = TestingSessionLocal()
    try:
        yield db
    finally:
        db.close()


app.dependency_overrides[get_db] = override_get_db
client = TestClient(app)


@pytest.fixture(autouse=True)
def _clean_table() -> Generator[None, None, None]:
    """各テスト前に watchlist_items を空にする。"""
    db = TestingSessionLocal()
    try:
        db.execute(delete(WatchlistItem))
        db.commit()
    finally:
        db.close()
    yield


def test_list_watchlist_empty() -> None:
    """登録がない状態で空リストが返ることを確認。"""
    response = client.get("/api/watchlist/")
    assert response.status_code == 200
    assert response.json() == []


def test_create_and_list_watchlist() -> None:
    """監視銘柄の登録と一覧取得ができることを確認。"""
    resp = client.post(
        "/api/watchlist/",
        json={"symbol": "US.AAPL", "name": "Apple Inc.", "market": "US", "enabled": True},
    )
    assert resp.status_code == 201
    data = resp.json()
    assert data["symbol"] == "US.AAPL"
    assert data["enabled"] is True

    resp2 = client.get("/api/watchlist/")
    assert len(resp2.json()) == 1

    resp3 = client.get("/api/watchlist/?enabled_only=true")
    assert len(resp3.json()) == 1


def test_create_duplicate_symbol_returns_409() -> None:
    """同一シンボルの重複登録で 409 が返ることを確認。"""
    client.post("/api/watchlist/", json={"symbol": "US.MSFT", "name": "Microsoft", "market": "US"})
    resp = client.post("/api/watchlist/", json={"symbol": "US.MSFT", "name": "Microsoft", "market": "US"})
    assert resp.status_code == 409


def test_update_watchlist() -> None:
    """監視銘柄の enabled フラグを更新できることを確認。"""
    resp = client.post(
        "/api/watchlist/",
        json={"symbol": "US.GOOG", "name": "Alphabet", "market": "US", "enabled": True},
    )
    item_id = resp.json()["id"]

    patch = client.patch(f"/api/watchlist/{item_id}", json={"enabled": False})
    assert patch.status_code == 200
    assert patch.json()["enabled"] is False


def test_delete_watchlist() -> None:
    """監視銘柄を削除できることを確認。"""
    resp = client.post(
        "/api/watchlist/",
        json={"symbol": "US.TSLA", "name": "Tesla", "market": "US"},
    )
    item_id = resp.json()["id"]

    delete = client.delete(f"/api/watchlist/{item_id}")
    assert delete.status_code == 204

    # 削除後にそのシンボルが一覧に含まれないことを確認
    get_resp = client.get("/api/watchlist/")
    symbols = [item["symbol"] for item in get_resp.json()]
    assert "US.TSLA" not in symbols


def test_repository_get_enabled() -> None:
    """有効な監視銘柄のみ取得できることを確認。"""
    db = next(override_get_db())
    try:
        repo = WatchlistRepository(db)
        item1 = WatchlistItem(symbol="US.AMD", name="AMD", market="US", enabled=True)
        item2 = WatchlistItem(symbol="US.INTC", name="Intel", market="US", enabled=False)
        db.add_all([item1, item2])
        db.commit()

        enabled = repo.get_enabled()
        assert len(enabled) == 1
        assert enabled[0].symbol == "US.AMD"
    finally:
        db.close()


def test_repository_get_by_symbol() -> None:
    """シンボル検索で正しく取得できることを確認。"""
    db = next(override_get_db())
    try:
        repo = WatchlistRepository(db)
        item = WatchlistItem(symbol="US.NVDA", name="NVIDIA", market="US")
        db.add(item)
        db.commit()

        found = repo.get_by_symbol("US.NVDA")
        assert found is not None
        assert found.name == "NVIDIA"
        assert repo.get_by_symbol("US.NONE") is None
    finally:
        db.close()
