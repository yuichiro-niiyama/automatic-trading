import uuid
from decimal import Decimal

from sqlalchemy.orm import Session

from app.core.config import Settings
from app.models.order import Order
from app.repositories.bot_setting_repository import BotSettingRepository
from app.repositories.order_repository import OrderRepository
from app.repositories.paper_position_repository import PaperPositionRepository
from app.schemas.order import CancelOrderResponse, PaperOrderRequest, PaperOrderResponse
from app.schemas.position import PaperPositionResponse, PaperPositionSummaryResponse
from app.services.audit_service import AuditService
from app.services.broker_service import BrokerService
from app.services.execution_simulator import ExecutionSimulator, FillDecision, FillResult
from app.services.notification_service import NotificationEvent, NotificationService
from app.services.order_validation_service import OrderValidationService
from app.services.risk_service import EmergencyStopResult, RiskCheckResult, RiskService


class PaperTradingService:
    """紙取引の注文ライフサイクル全体を管理するサービス。

    バリデーション → リスクチェック → 注文作成 → 約定シミュレーション → ポジション更新までを一括実行する。
    live モード時は confirmed フラグによる二段階確認が必要。
    """

    def __init__(self, db: Session, settings: Settings) -> None:
        """
        Args:
            db: SQLAlchemy セッション。
            settings: アプリケーション設定。
        """
        self.db = db
        self.settings = settings
        self.order_repo = OrderRepository(db)
        self.position_repo = PaperPositionRepository(db)
        self.bot_setting_repo = BotSettingRepository(db)
        self.validator = OrderValidationService()
        self.simulator = ExecutionSimulator()
        self.risk_service = RiskService(db, settings)
        self.audit = AuditService(db)
        self.notification = NotificationService()

    def place_order(self, request: PaperOrderRequest) -> PaperOrderResponse:
        """注文を受け付け、バリデーション → リスクチェック → 約定シミュレーションまで一括実行する。

        0. 取引モード確認（live 時は二段階確認）
        1. idempotency_key 重複チェック（既存注文があれば返却）
        2. リスクチェック（緊急停止・日次損失上限）
        3. BrokerService から現在価格と資金情報を取得
        4. バリデーション（資金余力・ポジション上限・二重発注・保有数量）
        5. 注文レコードを PENDING で作成
        6. ExecutionSimulator で約定判定（部分約定対応）

        Args:
            request: 注文内容（symbol, side, order_type, qty, limit_price, idempotency_key, confirmed）。

        Returns:
            作成された注文の結果（status が FILLED / PENDING / REJECTED のいずれか）。
        """
        # 0. 取引モード確認（live モード時は二段階確認）
        bot_setting = self.bot_setting_repo.get_latest()
        trading_mode = bot_setting.trading_mode
        if trading_mode == "live" and not request.confirmed:
            return PaperOrderResponse(
                symbol=request.symbol,
                side=request.side,
                order_type=request.order_type,
                qty=request.qty,
                limit_price=Decimal(str(request.limit_price)) if request.limit_price else None,
                status="CONFIRMATION_REQUIRED",
                message="Live mode requires order confirmation. Set confirmed=true to proceed.",
                confirmation_required=True,
            )

        # 1. idempotency_key 重複チェック
        if request.idempotency_key:
            existing = self.order_repo.find_by_idempotency_key(request.idempotency_key)
            if existing:
                return self._build_response(existing)

        # 2. リスクチェック
        risk = self.risk_service.check_before_order()
        if not risk.passed:
            order = self._create_rejected(request, risk.message)
            self.notification.notify(
                NotificationEvent.ORDER_REJECTED,
                f"{request.symbol} {request.side} rejected: {risk.message}",
                {"symbol": request.symbol, "side": request.side, "qty": request.qty, "reason": risk.message},
            )
            return self._build_response(order)

        # 3. 現在価格と資金情報を取得
        current_price, bid_price, ask_price = self._fetch_prices(request.symbol)
        available_cash = self._fetch_available_cash()
        if current_price <= 0:
            return self._build_response(
                self._create_rejected(request, "Failed to fetch current price."),
            )

        # 4. バリデーション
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
            order = self._create_rejected(request, validation.message)
            self.notification.notify(
                NotificationEvent.ORDER_REJECTED,
                f"{request.symbol} {request.side} validation failed: {validation.message}",
                {"symbol": request.symbol, "side": request.side, "qty": request.qty, "reason": validation.message},
            )
            return self._build_response(order)

        # 5. 注文レコード作成
        order = Order(
            symbol=request.symbol,
            side=request.side,
            order_type=request.order_type,
            qty=request.qty,
            limit_price=Decimal(str(request.limit_price)) if request.limit_price else None,
            idempotency_key=request.idempotency_key,
            status="PENDING",
            message="Order accepted.",
        )
        self.order_repo.create(order)
        self.audit.log("ORDER_CREATED", "order", str(order.id), {
            "symbol": order.symbol, "side": order.side, "order_type": order.order_type,
            "qty": order.qty, "trading_mode": trading_mode,
        })

        # 6. 約定シミュレーション
        result = self.simulator.evaluate(
            order,
            current_price=current_price,
            bid_price=bid_price,
            ask_price=ask_price,
        )
        self._apply_fill_result(order, result, current_price)

        return self._build_response(order)

    def get_positions(self) -> PaperPositionSummaryResponse:
        """保有ポジション一覧と資金サマリを返す。

        BrokerService から最新の口座情報を取得し、時価総額・利用可能資金を付加する。

        Returns:
            ポジション一覧と資金サマリを含む PaperPositionSummaryResponse。
        """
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
        """全注文の一覧を新しい順に返す。

        Returns:
            PaperOrderResponse のリスト。
        """
        return [self._build_response(o) for o in self.order_repo.get_all()]

    def evaluate_pending_orders(self) -> list[PaperOrderResponse]:
        """未決済（PENDING）注文を現在価格で再評価し、条件を満たせば約定させる。

        Returns:
            再評価後の全 PENDING 注文の結果リスト。
        """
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
            self._apply_fill_result(order, result, current_price)
            results.append(self._build_response(order))

        return results

    def cancel_order(self, order_id: uuid.UUID) -> CancelOrderResponse:
        """指定された注文をキャンセルする。

        キャンセル可能なのは PENDING または PARTIAL 状態の注文のみ。
        既に FILLED / CANCELED / REJECTED の注文はキャンセル不可。

        Args:
            order_id: キャンセルする注文の ID。

        Returns:
            キャンセル結果を含む CancelOrderResponse。

        Raises:
            ValueError: 注文が存在しない場合。
        """
        order = self.order_repo.get_by_id(order_id)
        if order is None:
            raise ValueError(f"Order not found: {order_id}")

        previous_status = order.status
        if previous_status in ("CANCELED", "FILLED", "REJECTED"):
            return CancelOrderResponse(
                order_id=order.id,
                symbol=order.symbol,
                previous_status=previous_status,
                current_status=previous_status,
                message=f"Cannot cancel order in {previous_status} status.",
            )

        self.order_repo.cancel_order(order)
        self.audit.log("ORDER_CANCELED", "order", str(order.id), {
            "symbol": order.symbol, "side": order.side, "qty": order.qty,
            "previous_status": previous_status,
        })
        self.notification.notify(
            NotificationEvent.ORDER_PENDING,
            f"Order {order.symbol} {order.side} canceled.",
            {"order_id": str(order.id), "symbol": order.symbol, "side": order.side},
        )
        return CancelOrderResponse(
            order_id=order.id,
            symbol=order.symbol,
            previous_status=previous_status,
            current_status=order.status,
            message="Order canceled.",
        )

    def close_all_positions(self, reason: str = "session_close") -> dict:
        """全保有ポジションを成行決済する。市場終了前の手仕舞い用。

        Args:
            reason: 決済理由。

        Returns:
            決済結果のサマリ（closed_count, failed_count, closed_symbols）。
        """
        positions = self.position_repo.get_all()
        closed: list[str] = []
        failed: list[str] = []

        for pos in positions:
            if pos.qty <= 0:
                continue
            current_price, _, _ = self._fetch_prices(pos.symbol)
            if current_price <= 0:
                failed.append(pos.symbol)
                continue

            order = Order(
                symbol=pos.symbol,
                side="SELL",
                order_type="MARKET",
                qty=pos.qty,
                price=pos.avg_cost_price,
                status="PENDING",
                message=f"Session close liquidation: {reason}.",
            )
            self.order_repo.create(order)
            self.audit.log("POSITION_CLOSED", "order", str(order.id), {
                "symbol": pos.symbol, "qty": pos.qty, "reason": reason,
            })

            result = self.simulator.evaluate(order, current_price=current_price)
            self._apply_fill_result(order, result, current_price)
            if order.status in ("FILLED", "PARTIAL"):
                closed.append(pos.symbol)
            else:
                failed.append(pos.symbol)

        return {
            "closed_count": len(closed),
            "failed_count": len(failed),
            "closed_symbols": closed,
            "failed_symbols": failed,
            "reason": reason,
        }

    # ------------------------------------------------------------------
    # Risk management delegation
    # ------------------------------------------------------------------

    def check_risk(self) -> RiskCheckResult:
        """保有ポジションの損切・利確を評価し、条件に達したものを決済する。

        Returns:
            損切・利確の判定結果を含む RiskCheckResult。
        """
        return self.risk_service.evaluate_positions()

    def activate_emergency_stop(self, reason: str = "manual") -> EmergencyStopResult:
        """緊急停止を有効化し、全ポジションを成行決済する。

        Args:
            reason: 停止理由。

        Returns:
            実行結果。
        """
        return self.risk_service.activate_emergency_stop(reason)

    def deactivate_emergency_stop(self) -> EmergencyStopResult:
        """緊急停止を解除する。

        Returns:
            実行結果。
        """
        return self.risk_service.deactivate_emergency_stop()

    # ------------------------------------------------------------------
    # private helpers
    # ------------------------------------------------------------------

    def _apply_fill_result(self, order: Order, result: FillResult, current_price: float) -> None:
        """FillResult に基づいて注文とポジションを更新する。

        FILL/PARTIAL の場合は filled_qty/filled_price を更新し、ポジション反映。
        PARTIAL 時は注文ステータスを "PARTIAL" に設定し、未約定残を保持。
        PENDING の場合はステータス・メッセージのみ更新。

        Args:
            order: 更新対象の Order。
            result: ExecutionSimulator の評価結果。
            current_price: 現在価格（fill_price が None のときのフォールバック）。
        """
        if result.decision in (FillDecision.FILL, FillDecision.PARTIAL):
            fill_price = result.fill_price or current_price
            order.filled_qty += result.filled_qty
            order.filled_price = Decimal(str(fill_price))
            # SELL 注文の場合はポジションの平均原価を order.price に設定（損益計算用）
            if order.side == "SELL" and order.price is None:
                pos = self.position_repo.get_by_symbol(order.symbol)
                if pos is not None:
                    order.price = pos.avg_cost_price
            order.message = result.message

            if result.decision == FillDecision.FILL:
                order.status = "FILLED"
            else:
                order.status = "PARTIAL"
            self.order_repo.update(order)

            qty_delta = result.filled_qty if order.side == "BUY" else -result.filled_qty
            self.position_repo.upsert(order.symbol, qty_delta, Decimal(str(fill_price)))

            self.notification.notify(
                NotificationEvent.ORDER_FILLED,
                f"{order.symbol} {order.side} {result.filled_qty}/{order.qty} @ {fill_price}",
                {"symbol": order.symbol, "side": order.side, "qty": result.filled_qty, "total_qty": order.qty, "price": fill_price},
            )
            event_type = "ORDER_FILLED" if result.decision == FillDecision.FILL else "ORDER_PARTIAL"
            self.audit.log(event_type, "order", str(order.id), {
                "symbol": order.symbol, "side": order.side,
                "filled_qty": result.filled_qty, "total_qty": order.qty, "fill_price": fill_price,
            })
        else:
            order.message = result.message
            self.order_repo.update(order)
            if result.decision == FillDecision.PENDING:
                self.notification.notify(
                    NotificationEvent.ORDER_PENDING,
                    f"{order.symbol} {order.side} {order.qty} pending: {result.message}",
                    {"symbol": order.symbol, "side": order.side, "qty": order.qty},
                )

    def _fetch_prices(self, symbol: str) -> tuple[float, float | None, float | None]:
        """BrokerService から指定銘柄の現在価格・bid・ask を取得する。

        Args:
            symbol: 銘柄コード。

        Returns:
            (current_price, bid_price, ask_price) のタプル。
            取得失敗時は (0.0, None, None)。
        """
        snapshot = BrokerService(self.settings).get_market_snapshot([symbol])
        if snapshot.status != "ok" or not snapshot.rows:
            return 0.0, None, None
        row = snapshot.rows[0]
        current = float(row.get("last_price", 0) or 0)
        bid = float(row.get("bid_price", 0) or 0) or None
        ask = float(row.get("ask_price", 0) or 0) or None
        return current, bid, ask

    def _fetch_available_cash(self) -> float:
        """BrokerService から口座の利用可能資金を取得する。

        Returns:
            利用可能資金。取得失敗時は 0.0。
        """
        account = BrokerService(self.settings).get_account_information()
        if account.status == "ok" and account.funds:
            return float(account.funds[0].get("cash", 0) or 0)
        return 0.0

    def _fetch_market_value(self) -> Decimal:
        """BrokerService から口座の時価総額を取得する。

        Returns:
            時価総額。取得失敗時は Decimal("0")。
        """
        account = BrokerService(self.settings).get_account_information()
        if account.status == "ok" and account.funds:
            return Decimal(str(account.funds[0].get("market_val", 0) or 0))
        return Decimal("0")

    def _create_rejected(self, request: PaperOrderRequest, message: str) -> Order:
        """バリデーション失敗時のリジェクト注文レコードを作成し DB に保存する。

        Args:
            request: 元の注文リクエスト。
            message: リジェクト理由。

        Returns:
            作成された REJECTED 状態の Order。
        """
        order = Order(
            symbol=request.symbol, side=request.side, order_type=request.order_type,
            qty=request.qty, limit_price=request.limit_price,
            idempotency_key=request.idempotency_key,
            status="REJECTED", message=message,
        )
        self.order_repo.create(order)
        self.audit.log("ORDER_REJECTED", "order", str(order.id), {
            "symbol": order.symbol, "side": order.side, "qty": order.qty, "reason": message,
        })
        return order

    @staticmethod
    def _build_response(order: Order) -> PaperOrderResponse:
        """Order モデルを PaperOrderResponse スキーマに変換する。

        Args:
            order: 変換元の Order モデル。

        Returns:
            変換された PaperOrderResponse。
        """
        return PaperOrderResponse(
            id=order.id,
            symbol=order.symbol,
            side=order.side,
            order_type=order.order_type,
            qty=order.qty,
            limit_price=order.limit_price,
            idempotency_key=order.idempotency_key,
            filled_qty=order.filled_qty,
            filled_price=order.filled_price,
            status=order.status,
            message=order.message,
            confirmation_required=False,
            created_at=order.created_at,
            updated_at=order.updated_at,
        )
