from decimal import Decimal

from sqlalchemy.orm import Session

from app.core.config import Settings
from app.models.order import Order
from app.repositories.order_repository import OrderRepository
from app.repositories.paper_position_repository import PaperPositionRepository
from app.schemas.order import PaperOrderRequest, PaperOrderResponse
from app.schemas.position import PaperPositionResponse, PaperPositionSummaryResponse
from app.services.broker_service import BrokerService
from app.services.execution_simulator import ExecutionSimulator, FillDecision
from app.services.order_validation_service import OrderValidationService


class PaperTradingService:
    """紙取引の注文ライフサイクル全体を管理するサービス。"""

    def __init__(self, db: Session, settings: Settings) -> None:
        self.db = db
        self.settings = settings
        self.order_repo = OrderRepository(db)
        self.position_repo = PaperPositionRepository(db)
        self.validator = OrderValidationService()
        self.simulator = ExecutionSimulator()

    def place_order(self, request: PaperOrderRequest) -> PaperOrderResponse:
        """注文を受け付け、バリデーション → 約定シミュレーションまで一括実行する。"""

        # 1. 現在価格と資金情報を取得
        current_price, bid_price, ask_price = self._fetch_prices(request.symbol)
        available_cash = self._fetch_available_cash()
        if current_price <= 0:
            return self._build_response(
                self._create_rejected(request, "Failed to fetch current price."),
            )

        # 2. バリデーション
        pos = self.position_repo.get_by_symbol(request.symbol)
        current_qty = pos.qty if pos else 0
        pending_orders = self.order_repo.get_pending_by_symbol(request.symbol, request.side)
        pending_qty = sum(o.qty - o.filled_qty for o in pending_orders)

        validation = self.validator.validate(
            symbol=request.symbol,
            side=request.side,
            qty=request.qty,
            price=current_price,
            available_cash=available_cash,
            current_position_qty=current_qty,
            existing_pending_qty=pending_qty,
        )
        if not validation.valid:
            return self._build_response(
                self._create_rejected(request, validation.message),
            )

        # 3. 注文レコード作成
        order = Order(
            symbol=request.symbol,
            side=request.side,
            order_type=request.order_type,
            qty=request.qty,
            limit_price=Decimal(str(request.limit_price)) if request.limit_price else None,
            status="PENDING",
            message="Order accepted.",
        )
        self.order_repo.create(order)

        # 4. 約定シミュレーション
        result = self.simulator.evaluate(
            order,
            current_price=current_price,
            bid_price=bid_price,
            ask_price=ask_price,
        )
        if result.decision == FillDecision.FILL:
            fill_price = result.fill_price or current_price
            order.filled_qty = order.qty
            order.filled_price = Decimal(str(fill_price))
            order.status = "FILLED"
            order.message = result.message
            self.order_repo.update(order)

            qty_delta = order.qty if order.side == "BUY" else -order.qty
            self.position_repo.upsert(order.symbol, qty_delta, Decimal(str(fill_price)))
        else:
            order.message = result.message
            self.order_repo.update(order)

        return self._build_response(order)

    def get_positions(self) -> PaperPositionSummaryResponse:
        """保有ポジション一覧と資金サマリを返す。"""
        positions = self.position_repo.get_all()
        pos_responses = [
            PaperPositionResponse(
                id=p.id, symbol=p.symbol, qty=p.qty,
                avg_cost_price=p.avg_cost_price, updated_at=p.updated_at,
            )
            for p in positions
        ]

        available_cash = self._fetch_available_cash()
        total_market_value = self._fetch_market_value()

        return PaperPositionSummaryResponse(
            positions=pos_responses,
            total_market_value=total_market_value,
            available_cash=available_cash,
            message="ok",
        )

    def get_orders(self) -> list[PaperOrderResponse]:
        """全注文の一覧を返す。"""
        return [self._build_response(o) for o in self.order_repo.list_all()]

    def evaluate_pending_orders(self) -> list[PaperOrderResponse]:
        """未決済注文を再評価し、約定条件を満たせば執行する。"""
        pending = self.order_repo.get_open_orders()
        results: list[PaperOrderResponse] = []

        for order in pending:
            current_price, bid_price, ask_price = self._fetch_prices(order.symbol)
            if current_price <= 0:
                results.append(self._build_response(order))
                continue

            result = self.simulator.evaluate(
                order,
                current_price=current_price,
                bid_price=bid_price,
                ask_price=ask_price,
            )
            if result.decision == FillDecision.FILL:
                fill_price = result.fill_price or current_price
                order.filled_qty = order.qty
                order.filled_price = Decimal(str(fill_price))
                order.status = "FILLED"
                order.message = result.message
                self.order_repo.update(order)

                qty_delta = order.qty if order.side == "BUY" else -order.qty
                self.position_repo.upsert(order.symbol, qty_delta, Decimal(str(fill_price)))
            results.append(self._build_response(order))

        return results

    # ------------------------------------------------------------------
    # private helpers
    # ------------------------------------------------------------------

    def _fetch_prices(self, symbol: str) -> tuple[float, float | None, float | None]:
        """銘柄の現在価格・bid・ask を取得する。"""
        snapshot = BrokerService(self.settings).get_market_snapshot([symbol])
        if snapshot.status != "ok" or not snapshot.rows:
            return 0.0, None, None
        row = snapshot.rows[0]
        current = float(row.get("last_price", 0) or 0)
        bid = float(row.get("bid_price", 0) or 0) or None
        ask = float(row.get("ask_price", 0) or 0) or None
        return current, bid, ask

    def _fetch_available_cash(self) -> float:
        """口座の利用可能資金を取得する。"""
        account = BrokerService(self.settings).get_account_information()
        if account.status == "ok" and account.funds:
            return float(account.funds[0].get("cash", 0) or 0)
        return 0.0

    def _fetch_market_value(self) -> Decimal:
        """口座の時価総額を取得する。"""
        account = BrokerService(self.settings).get_account_information()
        if account.status == "ok" and account.funds:
            return Decimal(str(account.funds[0].get("market_val", 0) or 0))
        return Decimal("0")

    def _create_rejected(self, request: PaperOrderRequest, message: str) -> Order:
        """リジェクトされた注文レコードを作成する。"""
        order = Order(
            symbol=request.symbol, side=request.side, order_type=request.order_type,
            qty=request.qty, limit_price=request.limit_price,
            status="REJECTED", message=message,
        )
        self.order_repo.create(order)
        return order

    @staticmethod
    def _build_response(order: Order) -> PaperOrderResponse:
        """Order モデルをレスポンススキーマに変換する。"""
        return PaperOrderResponse(
            id=order.id,
            symbol=order.symbol,
            side=order.side,
            order_type=order.order_type,
            qty=order.qty,
            limit_price=order.limit_price,
            filled_qty=order.filled_qty,
            filled_price=order.filled_price,
            status=order.status,
            message=order.message,
            created_at=order.created_at,
            updated_at=order.updated_at,
        )
