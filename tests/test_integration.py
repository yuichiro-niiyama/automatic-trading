"""Phase3 dry-run 統合テスト。

紙取引の全ライフサイクル（シグナル→注文→約定→ポジション→リスク管理）を
横断的に検証する。OpenD に依存するテストはスキップされる。
"""

import uuid
from collections.abc import Generator
from datetime import datetime, timezone
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, delete
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.database import get_db
from app.main import app
from app.models.bot_setting import BotSetting
from app.models.order import Order
from app.models.paper_position import PaperPosition
from app.models.risk_state import RiskState
from app.models.watchlist_item import WatchlistItem
from app.repositories.risk_state_repository import RiskStateRepository
from app.services.notification_service import (
    ConsoleNotificationBackend,
    NotificationEvent,
    NotificationService,
)

# ---------------------------------------------------------------------------
# Test infrastructure
# ---------------------------------------------------------------------------

engine = create_engine(
    "sqlite+pysqlite:///:memory:",
    future=True,
    poolclass=StaticPool,
    connect_args={"check_same_thread": False},
)
TestingSessionLocal = sessionmaker(bind=engine, autocommit=False, autoflush=False)

for table_cls in [WatchlistItem, Order, PaperPosition, RiskState, BotSetting]:
    table_cls.__table__.create(bind=engine, checkfirst=True)


def override_get_db() -> Generator[Session, None, None]:
    db = TestingSessionLocal()
    try:
        yield db
    finally:
        db.close()


app.dependency_overrides[get_db] = override_get_db
client = TestClient(app)


@pytest.fixture(autouse=True)
def _clean_all() -> Generator[None, None, None]:
    """全テストテーブルをクリーンアップする。"""
    db = TestingSessionLocal()
    try:
        for table_cls in [Order, PaperPosition, RiskState, WatchlistItem, BotSetting]:
            db.execute(delete(table_cls))
        db.commit()
    finally:
        db.close()
    yield


# ---------------------------------------------------------------------------
# 正常系（OpenD 不要）
# ---------------------------------------------------------------------------

class TestWatchlistLifecycle:
    """監視銘柄 CRUD の統合テスト。"""

    def test_watchlist_crud_lifecycle(self) -> None:
        """監視銘柄の登録→一覧→更新→削除が正常に動作する。"""
        resp = client.post(
            "/api/watchlist/",
            json={"symbol": "US.AAPL", "name": "Apple Inc.", "market": "US", "enabled": True},
        )
        assert resp.status_code == 201
        item_id = resp.json()["id"]

        resp = client.get("/api/watchlist/")
        assert len(resp.json()) == 1

        resp = client.patch(f"/api/watchlist/{item_id}", json={"enabled": False})
        assert resp.json()["enabled"] is False

        resp = client.delete(f"/api/watchlist/{item_id}")
        assert resp.status_code == 204

    def test_create_watchlist_with_minimal_fields(self) -> None:
        """最小限のフィールドで監視銘柄を作成できる（market はデフォルト US）。"""
        resp = client.post(
            "/api/watchlist/",
            json={"symbol": "US.VOO", "name": "Vanguard S&P 500"},
        )
        assert resp.status_code == 201
        assert resp.json()["market"] == "US"

    def test_create_watchlist_duplicate_returns_409(self) -> None:
        """同一シンボルの重複登録は 409。"""
        client.post("/api/watchlist/", json={"symbol": "US.IBM", "name": "IBM"})
        resp = client.post("/api/watchlist/", json={"symbol": "US.IBM", "name": "IBM"})
        assert resp.status_code == 409


# ---------------------------------------------------------------------------
# 異常系・境界値（OpenD 不要）
# ---------------------------------------------------------------------------

class TestValidationBoundaries:
    """リクエストバリデーションの境界値テスト。"""

    def test_paper_order_invalid_side_rejected(self) -> None:
        """無効な売買方向は 422（Pydantic バリデーション、BrokerService 未到達）。"""
        resp = client.post(
            "/api/paper/orders",
            json={"symbol": "US.AAPL", "side": "INVALID", "order_type": "MARKET", "qty": 10},
        )
        assert resp.status_code == 422

    def test_paper_order_missing_quantity_rejected(self) -> None:
        """数量指定なしは 422。"""
        resp = client.post(
            "/api/paper/orders",
            json={"symbol": "US.AAPL", "side": "BUY", "order_type": "MARKET"},
        )
        assert resp.status_code == 422


# ---------------------------------------------------------------------------
# 通知サービス（OpenD 不要）
# ---------------------------------------------------------------------------

class TestNotification:
    """通知サービスのテスト。"""

    def test_console_backend_logs_all_events(self, caplog: pytest.LogCaptureFixture) -> None:
        """全イベント種別が正しくログ出力される。"""
        caplog.set_level("INFO")
        backend = ConsoleNotificationBackend()

        for event in NotificationEvent:
            backend.send(event, f"test message for {event.value}", {"key": "value"})

        assert len(caplog.records) >= len(NotificationEvent)

    def test_notification_service_multicast(self, caplog: pytest.LogCaptureFixture) -> None:
        """複数バックエンドに一斉通知される。"""
        caplog.set_level("INFO")
        svc = NotificationService(backends=[ConsoleNotificationBackend(), ConsoleNotificationBackend()])
        svc.notify(NotificationEvent.ORDER_FILLED, "filled", {"qty": 10})
        assert len(caplog.records) == 2

    def test_notification_backend_failure_is_isolated(self, caplog: pytest.LogCaptureFixture) -> None:
        """バックエンドの1つが失敗しても他は正常に動作する。"""

        class FailingBackend(ConsoleNotificationBackend):
            def send(self, event: NotificationEvent, message: str, details: dict | None = None) -> None:
                raise RuntimeError("backend failure")

        caplog.set_level("INFO")
        svc = NotificationService(backends=[FailingBackend(), ConsoleNotificationBackend()])
        svc.notify(NotificationEvent.ORDER_FILLED, "test")
        assert len(caplog.records) >= 1


# ---------------------------------------------------------------------------
# リスク管理 API 統合テスト（要 OpenD）
# ---------------------------------------------------------------------------

@pytest.mark.skip(reason="OpenD の稼働が必要なため CI ではスキップ")
class TestRiskIntegrationRequiresOpenD:
    """リスク管理 API の統合テスト（OpenD 必須）。"""

    def test_emergency_stop_blocks_new_orders(self) -> None:
        """緊急停止が有効な場合、新規注文がリジェクトされる。"""
        db = next(override_get_db())
        try:
            bs = BotSetting(max_daily_loss=Decimal("1000"), take_profit_pct=Decimal("10"), stop_loss_pct=Decimal("5"))
            db.add(bs)
            db.commit()

            resp = client.post("/api/paper/emergency-stop?reason=integration test&activate=true")
            assert resp.json()["activated"] is True

            resp = client.post(
                "/api/paper/orders",
                json={"symbol": "US.AAPL", "side": "BUY", "order_type": "MARKET", "qty": 10},
            )
            assert resp.json()["status"] == "REJECTED"
            assert "Emergency stop" in resp.json()["message"]
        finally:
            db.close()

    def test_daily_loss_limit_blocks_orders(self) -> None:
        """日次損失が上限を超えると新規注文がブロックされる。"""
        db = next(override_get_db())
        try:
            bs = BotSetting(max_daily_loss=Decimal("100"), take_profit_pct=Decimal("10"), stop_loss_pct=Decimal("5"))
            db.add(bs)

            order = Order(
                id=uuid.uuid4(),
                symbol="US.AAPL", side="SELL", order_type="MARKET",
                qty=10, price=Decimal("150.0"), filled_qty=10, filled_price=Decimal("130.0"),
                status="FILLED",
                created_at=datetime.now(timezone.utc),
                updated_at=datetime.now(timezone.utc),
            )
            db.add(order)
            db.commit()

            resp = client.post(
                "/api/paper/orders",
                json={"symbol": "US.MSFT", "side": "BUY", "order_type": "MARKET", "qty": 10},
            )
            assert resp.json()["status"] == "REJECTED"
            assert "loss limit" in resp.json()["message"].lower()
        finally:
            db.close()

    def test_emergency_stop_deactivate_when_not_active(self) -> None:
        """緊急停止が無効の状態で解除してもエラーにならない。"""
        resp = client.post("/api/paper/emergency-stop?reason=test&activate=false")
        assert resp.status_code == 200
        assert resp.json()["activated"] is False


# ---------------------------------------------------------------------------
# 紙取引 API 統合テスト（要 OpenD）
# ---------------------------------------------------------------------------

@pytest.mark.skip(reason="OpenD の稼働が必要なため CI ではスキップ")
class TestPaperTradingRequiresOpenD:
    """紙取引 API の統合テスト（OpenD 必須）。"""

    def test_order_rejected_when_no_price(self) -> None:
        """価格を取得できない銘柄はリジェクトされる。"""
        resp = client.post(
            "/api/paper/orders",
            json={"symbol": "US.NONEXISTENT", "side": "BUY", "order_type": "MARKET", "qty": 10},
        )
        assert resp.status_code == 201
        assert resp.json()["status"] == "REJECTED"
        assert "Failed to fetch" in resp.json()["message"]

    def test_emergency_stop_close_positions(self) -> None:
        """緊急停止により保有ポジションが決済される。"""
        db = next(override_get_db())
        try:
            bs = BotSetting(max_daily_loss=Decimal("1000"), take_profit_pct=Decimal("10"), stop_loss_pct=Decimal("5"))
            db.add(bs)
            pos = PaperPosition(symbol="US.AAPL", qty=10, avg_cost_price=Decimal("150.0"))
            db.add(pos)
            db.commit()

            resp = client.post("/api/paper/emergency-stop?reason=test&activate=true")
            assert resp.json()["activated"] is True

            state_repo = RiskStateRepository(db)
            assert state_repo.get_current().emergency_stop_active is True
        finally:
            db.close()
