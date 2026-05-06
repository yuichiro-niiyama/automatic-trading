import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from sqlalchemy.orm import Session

from app.core.config import Settings
from app.models.order import Order
from app.repositories.bot_setting_repository import BotSettingRepository
from app.repositories.order_repository import OrderRepository
from app.repositories.paper_position_repository import PaperPositionRepository
from app.schemas.order import CancelOrderResponse, PaperOrderRequest, PaperOrderResponse
from app.schemas.position import (
    OrderSyncItem,
    OrderSyncResponse,
    PaperPositionResponse,
    PaperPositionSummaryResponse,
    PositionSyncItem,
    PositionSyncResponse,
)
from app.services.audit_service import AuditService
from app.services.broker_service import BrokerService
from app.services.notification_service import NotificationEvent, NotificationService
from app.services.order_validation_service import OrderValidationService
from app.services.risk_service import EmergencyStopResult, RiskCheckResult, RiskService


class PaperTradingService:
    """paper/live 取引の注文ライフサイクル全体を管理するサービス。

    バリデーション → リスクチェック → BrokerService 経由で moomoo に発注 → ステータス同期。
    live モード時は confirmed フラグによる二段階確認が必要。
    """

    # moomoo の order_status から内部ステータスへの対応
    _STATUS_MAP: dict[str, str] = {
        "SUBMITTED": "PENDING",
        "SUBMITTING": "PENDING",
        "WAITING_SUBMIT": "PENDING",
        "UNSUBMITTED": "PENDING",
        "FILLED_ALL": "FILLED",
        "FILLED_PART": "PARTIAL",
        "CANCELLED_ALL": "CANCELED",
        "CANCELLED_PART": "CANCELED",
        "CANCELLING_ALL": "CANCELED",
        "CANCELLING_PART": "CANCELED",
        "FILL_CANCELLED": "FILLED",
        "FAILED": "REJECTED",
        "SUBMIT_FAILED": "REJECTED",
        "TIMEOUT": "REJECTED",
        "DISABLED": "CANCELED",
        "DELETED": "CANCELED",
    }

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
        self.broker = BrokerService(settings)
        self.risk_service = RiskService(db, settings)
        self.audit = AuditService(db)
        self.notification = NotificationService()

    def place_order(self, request: PaperOrderRequest) -> PaperOrderResponse:
        """注文を受け付け、バリデーション → リスクチェック → 約定シミュレーションまで一括実行する。

        0. 取引モード確認（live 時は二段階確認）
        1. idempotency_key 重複チェック（既存注文があれば返却）
        2. BrokerService から現在価格と資金情報を取得
        3. リスクチェック（緊急停止・日次損失上限・ポジション数上限・資金配分上限）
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

        # 2. 現在価格と資金情報を取得
        current_price, _, _ = self._fetch_prices(request.symbol)
        available_cash = self._fetch_available_cash()
        if current_price <= 0:
            return self._build_response(
                self._create_rejected(request, "Failed to fetch current price."),
            )

        # 3. リスクチェック（緊急停止・日次損失・ポジション数・資金配分）
        investment_amount = Decimal(str(current_price)) * request.qty
        risk = self.risk_service.check_before_order(request.symbol, investment_amount)
        if not risk.passed:
            order = self._create_rejected(request, risk.message)
            self.notification.notify(
                NotificationEvent.ORDER_REJECTED,
                f"{request.symbol} {request.side} rejected: {risk.message}",
                {"symbol": request.symbol, "side": request.side, "qty": request.qty, "reason": risk.message},
            )
            return self._build_response(order)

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

        # 5. moomoo に発注
        limit_price = float(request.limit_price) if request.limit_price else None
        result = self.broker.place_order(
            symbol=request.symbol,
            side=request.side,
            order_type=request.order_type,
            qty=request.qty,
            price=limit_price,
        )

        if result["status"] != "ok":
            order = self._create_rejected(request, f"Broker rejected: {result['message']}")
            return self._build_response(order)

        broker_order_id = result["broker_order_id"]

        # 6. 注文レコード作成（moomoo の broker_order_id を紐付け）
        order = Order(
            symbol=request.symbol,
            side=request.side,
            order_type=request.order_type,
            qty=request.qty,
            limit_price=Decimal(str(limit_price)) if limit_price else None,
            broker_order_id=broker_order_id,
            idempotency_key=request.idempotency_key,
            strategy_name=request.strategy_name,
            status="PENDING",
            message="Order sent to broker.",
        )
        self.order_repo.create(order)
        self.audit.log("ORDER_CREATED", "order", str(order.id), {
            "symbol": order.symbol, "side": order.side, "order_type": order.order_type,
            "qty": order.qty, "broker_order_id": broker_order_id, "trading_mode": trading_mode,
        })

        # 7. moomoo から注文ステータスを同期
        self._sync_order_with_broker(order)

        return self._build_response(order)

    def get_positions(self, source: str = "broker") -> PaperPositionSummaryResponse:
        """保有ポジション一覧と資金サマリを返す。

        デフォルトは moomoo からリアルタイム取得する。
        source="local" を指定すると paper_positions テーブルから取得する。

        Args:
            source: データソース。"broker"（デフォルト）または "local"。

        Returns:
            ポジション一覧と資金サマリを含む PaperPositionSummaryResponse。
        """
        if source != "local":
            return self._get_broker_positions()

        # 既存のローカルDB取得ロジック
        positions = self.position_repo.get_all()

        symbols = list({p.symbol for p in positions})
        price_map: dict[str, float] = {}
        if symbols:
            quote = self.broker.get_stock_quote(symbols)
            if quote.status == "ok" and quote.rows:
                for row in quote.rows:
                    code = str(row.get("code", ""))
                    last = float(row.get("last_price", 0) or 0)
                    if code and last > 0:
                        price_map[code] = last
            if not price_map:
                snapshot = self.broker.get_market_snapshot(symbols)
                if snapshot.status == "ok":
                    for row in snapshot.rows:
                        code = str(row.get("code", ""))
                        last = float(row.get("last_price", 0) or 0)
                        if code and last > 0:
                            price_map[code] = last

        pos_responses = [
            PaperPositionResponse(
                id=p.id, symbol=p.symbol, qty=p.qty,
                avg_cost_price=p.avg_cost_price, updated_at=p.updated_at,
                current_price=(
                    Decimal(str(price_map[p.symbol])) if p.symbol in price_map else None
                ),
                market_value=(
                    Decimal(str(price_map[p.symbol] * p.qty)) if p.symbol in price_map else None
                ),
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

    def get_orders(self, source: str = "broker") -> list[PaperOrderResponse]:
        """全注文の一覧を新しい順に返す。

        デフォルトは moomoo からリアルタイム取得する。
        source="local" でローカルDBから取得する。

        Args:
            source: データソース。"broker"（デフォルト）または "local"。

        Returns:
            PaperOrderResponse のリスト。
        """
        if source != "local":
            return self._get_broker_orders()
        return [self._build_response(o) for o in self.order_repo.get_all()]

    def evaluate_pending_orders(self) -> list[PaperOrderResponse]:
        """未決済（PENDING/PARTIAL）注文を moomoo と同期し、ステータスを更新する。

        Returns:
            同期後の全未決済注文の結果リスト。
        """
        pending = self.order_repo.get_open_orders()
        results: list[PaperOrderResponse] = []

        for order in pending:
            if order.broker_order_id:
                self._sync_order_with_broker(order)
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

        # moomoo 側でキャンセル（broker_order_id がある場合）
        if order.broker_order_id:
            self.broker.cancel_order(order.broker_order_id)

        self.order_repo.cancel_order(order)
        self.audit.log("ORDER_CANCELED", "order", str(order.id), {
            "symbol": order.symbol, "side": order.side, "qty": order.qty,
            "previous_status": previous_status, "broker_order_id": order.broker_order_id,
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
        """全保有ポジションを成行決済する。

        買いポジション（qty>0）は売却、空売りポジション（qty<0）は買戻しで決済する。

        Args:
            reason: 決済理由。

        Returns:
            決済結果のサマリ（closed_count, failed_count, closed_symbols）。
        """
        positions = self.position_repo.get_all()
        closed: list[str] = []
        failed: list[str] = []

        for pos in positions:
            if pos.qty == 0:
                continue

            if pos.qty > 0:
                side = "SELL"
                qty = pos.qty
            else:
                side = "BUY"
                qty = abs(pos.qty)

            result = self.broker.place_order(
                symbol=pos.symbol,
                side=side,
                order_type="MARKET",
                qty=qty,
            )
            if result["status"] != "ok":
                failed.append(pos.symbol)
                continue

            broker_order_id = result["broker_order_id"]
            order = Order(
                symbol=pos.symbol,
                side=side,
                order_type="MARKET",
                qty=qty,
                price=pos.avg_cost_price,
                broker_order_id=broker_order_id,
                status="PENDING",
                message=f"Session close liquidation: {reason}.",
            )
            self.order_repo.create(order)
            self.audit.log("POSITION_CLOSED", "order", str(order.id), {
                "symbol": pos.symbol, "qty": qty, "side": side, "reason": reason, "broker_order_id": broker_order_id,
            })

            self._sync_order_with_broker(order)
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
    # Broker sync
    # ------------------------------------------------------------------

    def sync_positions(self) -> PositionSyncResponse:
        """moomoo からポジションを取得し、ローカルの paper_positions を上書きする。

        moomoo を正とする。moomoo に存在しないローカルポジションはゼロクリアされる。

        Returns:
            差分サマリを含む PositionSyncResponse。
        """
        broker_resp = self.broker.get_positions()
        if broker_resp.status != "ok":
            return PositionSyncResponse(
                status="error",
                message=f"Broker position fetch failed: {broker_resp.message}",
            )

        broker_symbols: set[str] = set()
        added: list[PositionSyncItem] = []
        updated: list[PositionSyncItem] = []
        removed: list[PositionSyncItem] = []

        local_map = {p.symbol: p for p in self.position_repo.get_all()}

        for bp in broker_resp.positions:
            symbol = str(bp.get("code", ""))
            if not symbol:
                continue
            broker_symbols.add(symbol)

            qty = int(bp.get("qty", 0) or 0)
            cost = Decimal(str(bp.get("cost_price", 0) or 0))

            if qty == 0:
                continue

            local = local_map.get(symbol)
            if local is None:
                self.position_repo.set_position(symbol, qty, cost)
                added.append(PositionSyncItem(
                    symbol=symbol, action="added",
                    new_qty=qty, new_cost_price=cost,
                ))
            elif local.qty != qty or local.avg_cost_price != cost:
                old_qty, old_cost = local.qty, local.avg_cost_price
                self.position_repo.set_position(symbol, qty, cost)
                updated.append(PositionSyncItem(
                    symbol=symbol, action="updated",
                    old_qty=old_qty, new_qty=qty,
                    old_cost_price=old_cost, new_cost_price=cost,
                ))

        for symbol, pos in local_map.items():
            if symbol not in broker_symbols:
                old_qty, old_cost = pos.qty, pos.avg_cost_price
                self.position_repo.remove_position(symbol)
                removed.append(PositionSyncItem(
                    symbol=symbol, action="removed",
                    old_qty=old_qty, new_qty=0,
                    old_cost_price=old_cost, new_cost_price=None,
                ))

        return PositionSyncResponse(
            status="ok",
            added=added,
            updated=updated,
            removed=removed,
            message=f"Synced {len(added)} added, {len(updated)} updated, {len(removed)} removed.",
        )

    def sync_orders(self) -> OrderSyncResponse:
        """moomoo から当日注文を取得し、ローカルの orders テーブルと同期する。

        未登録の注文は新規作成、既存注文はステータス・約定数量を更新する。

        Returns:
            差分サマリを含む OrderSyncResponse。
        """
        broker_resp = self.broker.get_orders(history=False)
        if broker_resp.status != "ok":
            return OrderSyncResponse(
                status="error",
                message=f"Broker order fetch failed: {broker_resp.message}",
            )

        created: list[OrderSyncItem] = []
        updated: list[OrderSyncItem] = []
        unchanged = 0

        for bo in broker_resp.orders:
            broker_order_id = str(bo.get("order_id", ""))
            if not broker_order_id:
                continue

            moomoo_status = str(bo.get("order_status", ""))
            internal_status = self._STATUS_MAP.get(moomoo_status, "PENDING")
            symbol = str(bo.get("code", ""))
            side = str(bo.get("trd_side", ""))
            order_type = str(bo.get("order_type", "NORMAL"))
            qty = int(bo.get("qty", 0) or 0)
            price = float(bo.get("price", 0) or 0)
            dealt_qty = int(bo.get("dealt_qty", 0) or 0)
            dealt_avg = float(bo.get("dealt_avg_price", 0) or 0)

            # moomoo の create_time は米国東部時間。UTCに変換（EDT=UTC-4, EST=UTC-5）
            create_time_str = str(bo.get("create_time", ""))
            try:
                dt = datetime.strptime(create_time_str, "%Y-%m-%d %H:%M:%S")
                offset = timedelta(hours=4) if dt.month in (3, 4, 5, 6, 7, 8, 9, 10) else timedelta(hours=5)
                order_time = (dt + offset).replace(tzinfo=timezone.utc)
            except ValueError:
                order_time = datetime.now(timezone.utc)

            local = self.order_repo.find_by_broker_order_id(broker_order_id)
            if local is None:
                session = str(bo.get("session", ""))
                session_label = {"RTH": "立会", "ETH": "時間外"}.get(session, session)
                order = Order(
                    broker_order_id=broker_order_id,
                    symbol=symbol,
                    side=side,
                    order_type=order_type,
                    qty=qty,
                    limit_price=Decimal(str(price)) if price > 0 else None,
                    filled_qty=dealt_qty,
                    filled_price=Decimal(str(dealt_avg)) if dealt_avg > 0 else None,
                    status=internal_status,
                    message=f"{moomoo_status} [{session_label}]",
                    created_at=order_time,
                    updated_at=order_time,
                )
                self.order_repo.create(order)
                created.append(OrderSyncItem(
                    broker_order_id=broker_order_id,
                    symbol=symbol, side=side,
                    action="created", new_status=internal_status,
                ))
            else:
                if local.status != internal_status or local.filled_qty != dealt_qty:
                    prev = local.status
                    local.status = internal_status
                    local.filled_qty = dealt_qty
                    if dealt_avg > 0:
                        local.filled_price = Decimal(str(dealt_avg))
                    local.message = f"Synced from broker: {moomoo_status}"
                    self.order_repo.update(local)
                    updated.append(OrderSyncItem(
                        broker_order_id=broker_order_id,
                        symbol=local.symbol, side=local.side,
                        action="updated", previous_status=prev,
                        new_status=internal_status,
                    ))
                else:
                    unchanged += 1

        return OrderSyncResponse(
            status="ok",
            created=created,
            updated=updated,
            unchanged_count=unchanged,
            message=f"Synced {len(created)} created, {len(updated)} updated, {unchanged} unchanged.",
        )

    # ------------------------------------------------------------------
    # private helpers
    # ------------------------------------------------------------------

    def _get_broker_positions(self) -> PaperPositionSummaryResponse:
        """moomoo から直接ポジションを取得する（ローカルDB不使用）。

        ポジションの数量・取得単価は moomoo の position_list_query を正とし、
        現在価格・時価評価額は get_market_snapshot でリアルタイム取得する。

        Returns:
            ブローカーソースの PaperPositionSummaryResponse。
        """
        broker_resp = self.broker.get_positions()
        if broker_resp.status != "ok":
            return PaperPositionSummaryResponse(
                positions=[],
                total_market_value=Decimal("0"),
                available_cash=Decimal("0"),
                message=f"Broker position fetch failed: {broker_resp.message}",
            )

        from datetime import datetime, timezone

        # まずポジション一覧を構築
        pos_list: list[dict] = []
        symbols: list[str] = []
        for bp in broker_resp.positions:
            symbol = str(bp.get("code", ""))
            qty = int(bp.get("qty", 0) or 0)
            if qty == 0 or not symbol:
                continue
            pos_list.append({
                "symbol": symbol,
                "qty": qty,
                "cost_price": Decimal(str(bp.get("cost_price", 0) or 0)),
            })
            symbols.append(symbol)

        diag: list[str] = [f"positions={len(pos_list)}"]

        # リアルタイム現在価格を取得（時間外は stock_quote、失敗時は snapshot にフォールバック）
        price_map: dict[str, float] = {}
        if symbols:
            quote = self.broker.get_stock_quote(symbols)
            if quote.status == "ok" and quote.rows:
                for row in quote.rows:
                    code = str(row.get("code", ""))
                    last = float(row.get("last_price", 0) or 0)
                    if code and last > 0:
                        price_map[code] = last
            # stock_quote 失敗時は market_snapshot にフォールバック
            if not price_map:
                diag.append(f"quote_failed, fallback to snapshot")
                snapshot = self.broker.get_market_snapshot(symbols)
                if snapshot.status == "ok":
                    for row in snapshot.rows:
                        code = str(row.get("code", ""))
                        last = float(row.get("last_price", 0) or 0)
                        if code and last > 0:
                            price_map[code] = last
                diag.append(f"snapshot prices={len(price_map)}/{len(symbols)}")
            else:
                diag.append(f"quote=ok prices={len(price_map)}/{len(symbols)} symbols={symbols}")

        pos_responses: list[PaperPositionResponse] = []
        total_market_value_snapshot = Decimal("0")
        priced_count = 0
        for p in pos_list:
            sym = p["symbol"]
            realtime_price = price_map.get(sym)
            current_price = Decimal(str(realtime_price)) if realtime_price else None
            market_value = current_price * p["qty"] if current_price else None
            if market_value:
                total_market_value_snapshot += market_value
                priced_count += 1
            pos_uuid = uuid.uuid5(uuid.NAMESPACE_OID, sym)
            pos_responses.append(PaperPositionResponse(
                id=pos_uuid,
                symbol=sym,
                qty=p["qty"],
                avg_cost_price=p["cost_price"],
                current_price=current_price,
                market_value=market_value,
                updated_at=datetime.now(timezone.utc),
            ))

        diag.append(f"priced={priced_count}/{len(pos_list)} mktval_snapshot={total_market_value_snapshot}")

        available_cash = self._fetch_available_cash()
        diag.append(f"cash={available_cash}")

        # 時価総額は snapshot ベースの値を使用（取得失敗時は account info からフォールバック）
        if total_market_value_snapshot == 0 and pos_responses:
            total_market_value_snapshot = self._fetch_market_value()
            diag.append(f"fallback_mktval={total_market_value_snapshot}")

        now_utc = datetime.now(timezone.utc).strftime("%H:%M:%S")
        return PaperPositionSummaryResponse(
            positions=pos_responses,
            total_market_value=total_market_value_snapshot,
            available_cash=available_cash,
            message=f"[DIAG {now_utc} UTC] broker_positions={len(broker_resp.positions)} {', '.join(diag)}",
        )

    # ------------------------------------------------------------------
    def _get_broker_orders(self) -> list[PaperOrderResponse]:
        """moomoo から当日注文を直接取得する（ローカルDB不使用）。

        Returns:
            PaperOrderResponse のリスト（新しい順）。
        """
        from datetime import datetime, timezone

        broker_resp = self.broker.get_orders(history=False)
        if broker_resp.status != "ok":
            return []

        results: list[PaperOrderResponse] = []
        for bo in broker_resp.orders:
            broker_order_id = str(bo.get("order_id", ""))
            if not broker_order_id:
                continue

            moomoo_status = str(bo.get("order_status", ""))
            internal_status = self._STATUS_MAP.get(moomoo_status, "PENDING")
            symbol = str(bo.get("code", ""))
            side = str(bo.get("trd_side", ""))
            order_type = str(bo.get("order_type", "NORMAL"))
            qty = int(bo.get("qty", 0) or 0)
            price = float(bo.get("price", 0) or 0)
            dealt_qty = int(bo.get("dealt_qty", 0) or 0)
            dealt_avg = float(bo.get("dealt_avg_price", 0) or 0)

            # moomoo の create_time は米国東部時間。UTCに変換（EDT=UTC-4, EST=UTC-5）
            create_time_str = str(bo.get("create_time", ""))
            try:
                dt = datetime.strptime(create_time_str, "%Y-%m-%d %H:%M:%S")
                offset = timedelta(hours=4) if dt.month in (3, 4, 5, 6, 7, 8, 9, 10) else timedelta(hours=5)
                order_time = (dt + offset).replace(tzinfo=timezone.utc)
            except ValueError:
                order_time = datetime.now(timezone.utc)

            # broker_order_id から React key 用の一意な UUID を生成
            order_uuid = uuid.uuid5(uuid.NAMESPACE_OID, broker_order_id)

            session = str(bo.get("session", ""))
            session_label = {"RTH": "立会", "ETH": "時間外"}.get(session, session)
            results.append(PaperOrderResponse(
                id=order_uuid,
                symbol=symbol,
                side=side,
                order_type=order_type,
                qty=qty,
                limit_price=Decimal(str(price)) if price > 0 else None,
                broker_order_id=broker_order_id,
                filled_qty=dealt_qty,
                filled_price=Decimal(str(dealt_avg)) if dealt_avg > 0 else None,
                status=internal_status,
                message=f"{moomoo_status} [{session_label}]",
                created_at=order_time,
                updated_at=order_time,
            ))

        # 新しい順にソート
        results.sort(key=lambda r: r.created_at or datetime.min.replace(tzinfo=timezone.utc), reverse=True)
        return results

    # existing private helpers (continued)
    # ------------------------------------------------------------------

    def _sync_order_with_broker(self, order: Order) -> None:
        """moomoo から注文ステータスを同期し、約定していればポジションを更新する。

        Args:
            order: 同期対象の Order（broker_order_id 必須）。
        """
        if not order.broker_order_id:
            return

        rows = self.broker.sync_order_status(broker_order_id=order.broker_order_id)
        if not rows or rows[0].get("status") == "error":
            return

        row = rows[0]
        moomoo_status = str(row.get("order_status", ""))
        internal_status = self._STATUS_MAP.get(moomoo_status, "PENDING")

        # 既に同じ状態ならスキップ
        if internal_status == order.status and order.filled_qty == int(row.get("dealt_qty", 0) or 0):
            return

        previous_status = order.status
        order.status = internal_status

        # 約定数量・価格を更新
        dealt_qty = int(row.get("dealt_qty", 0) or 0)
        dealt_avg = float(row.get("dealt_avg_price", 0) or 0)

        if dealt_qty > 0 and dealt_qty != order.filled_qty:
            new_filled = dealt_qty - order.filled_qty
            order.filled_qty = dealt_qty
            order.filled_price = Decimal(str(dealt_avg)) if dealt_avg > 0 else order.filled_price

            # 注文の原価をポジションから設定（SELL=買い決済, BUY=空売り買戻し）
            if order.price is None:
                pos = self.position_repo.get_by_symbol(order.symbol)
                if pos is not None:
                    order.price = pos.avg_cost_price

            qty_delta = new_filled if order.side == "BUY" else -new_filled
            self.position_repo.upsert(order.symbol, qty_delta, Decimal(str(dealt_avg)))

        order.message = f"Broker status: {moomoo_status}"

        if internal_status in ("FILLED", "PARTIAL") and previous_status != internal_status:
            event_type = "ORDER_FILLED" if internal_status == "FILLED" else "ORDER_PARTIAL"
            self.audit.log(event_type, "order", str(order.id), {
                "symbol": order.symbol, "side": order.side,
                "filled_qty": order.filled_qty, "total_qty": order.qty, "fill_price": dealt_avg,
                "broker_status": moomoo_status,
            })
            self.notification.notify(
                NotificationEvent.ORDER_FILLED,
                f"{order.symbol} {order.side} {order.filled_qty}/{order.qty} @ {dealt_avg}",
                {"symbol": order.symbol, "side": order.side, "qty": order.filled_qty, "total_qty": order.qty, "price": dealt_avg},
            )

        self.order_repo.update(order)

    def _fetch_prices(self, symbol: str) -> tuple[float, float | None, float | None]:
        """BrokerService から指定銘柄の現在価格・bid・ask を取得する。

        Args:
            symbol: 銘柄コード。

        Returns:
            (current_price, bid_price, ask_price) のタプル。
            取得失敗時は (0.0, None, None)。
        """
        snapshot = self.broker.get_market_snapshot([symbol])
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
        account = self.broker.get_account_information()
        if account.status == "ok" and account.funds:
            return float(account.funds[0].get("cash", 0) or 0)
        return 0.0

    def _fetch_market_value(self) -> Decimal:
        """BrokerService から口座の時価総額を取得する。

        Returns:
            時価総額。取得失敗時は Decimal("0")。
        """
        account = self.broker.get_account_information()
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
            strategy_name=request.strategy_name,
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
            broker_order_id=order.broker_order_id,
            idempotency_key=order.idempotency_key,
            strategy_name=order.strategy_name,
            filled_qty=order.filled_qty,
            filled_price=order.filled_price,
            status=order.status,
            message=order.message,
            confirmation_required=False,
            created_at=order.created_at,
            updated_at=order.updated_at,
        )
