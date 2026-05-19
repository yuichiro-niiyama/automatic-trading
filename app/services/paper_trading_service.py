import logging
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo
from decimal import Decimal

from sqlalchemy.orm import Session

logger = logging.getLogger(__name__)

from app.core.config import Settings
from app.models.order import Order
from app.repositories.bot_setting_repository import BotSettingRepository
from app.repositories.system_setting_repository import SystemSettingRepository
from app.repositories.order_repository import OrderRepository
from app.repositories.paper_position_repository import PaperPositionRepository
from app.schemas.order import CancelOrderResponse, PaperOrderRequest, PaperOrderResponse
from app.schemas.position import (
    OrderSyncItem,
    OrderSyncResponse,
    PositionAutoTradeToggleResponse,
    PaperPositionResponse,
    PaperPositionSummaryResponse,
    PositionSyncItem,
    PositionSyncResponse,
)
from app.services.audit_service import AuditService
from app.services.broker_service import BrokerService
from app.services.moomoo_client import MoomooClient
from app.services.trading_profile import TradingProfile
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

    @dataclass
    class RuntimeTradingSnapshot:
        """同一サイクル内で共有する取引用スナップショット。"""

        price_by_symbol: dict[str, float] | None = None
        available_cash: float | None = None

    def __init__(
        self,
        db: Session,
        settings: Settings,
        broker: BrokerService | None = None,
        risk_service: RiskService | None = None,
        runtime_snapshot: RuntimeTradingSnapshot | None = None,
    ) -> None:
        """
        Args:
            db: SQLAlchemy セッション。
            settings: アプリケーション設定。
            broker: 共有利用する BrokerService。未指定時は新規生成。
            risk_service: 共有利用する RiskService。未指定時は新規生成。
            runtime_snapshot: 同一サイクル内で共有する broker データ。
        """
        self.db = db
        self.settings = settings
        self.bot_setting_repo = BotSettingRepository(db)
        self.system_setting_repo = SystemSettingRepository(db)
        system_setting = self.system_setting_repo.get_latest()
        self.trading_mode = system_setting.trading_mode
        self.order_repo = OrderRepository(db)
        self.position_repo = PaperPositionRepository(db, trading_mode=self.trading_mode)
        self.validator = OrderValidationService()
        if broker:
            self.broker = broker
        else:
            client = MoomooClient(settings.moomoo_opend_host, settings.moomoo_opend_port)
            profile = TradingProfile.create(client, settings, db_system=system_setting)
            self.broker = BrokerService(client, profile)
        self.risk_service = risk_service or RiskService(db, settings, broker=self.broker)
        self.audit = AuditService(db)
        self.notification = NotificationService()
        self.runtime_snapshot = runtime_snapshot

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
        trading_mode = self.trading_mode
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
            return self._build_rejected_response(request, "Failed to fetch current price.")

        # 3. リスクチェック（緊急停止・日次損失・ポジション数・資金配分）
        investment_amount = Decimal(str(current_price)) * Decimal(str(request.qty))
        risk = self.risk_service.check_before_order(request.symbol, investment_amount)
        if not risk.passed:
            self.notification.notify(
                NotificationEvent.ORDER_REJECTED,
                f"{request.symbol} {request.side} rejected: {risk.message}",
                {"symbol": request.symbol, "side": request.side, "qty": request.qty, "reason": risk.message},
            )
            return self._build_rejected_response(request, risk.message)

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
            self.notification.notify(
                NotificationEvent.ORDER_REJECTED,
                f"{request.symbol} {request.side} validation failed: {validation.message}",
                {"symbol": request.symbol, "side": request.side, "qty": request.qty, "reason": validation.message},
            )
            return self._build_rejected_response(request, validation.message)

        # 5. moomoo に発注
        limit_price = float(request.limit_price) if request.limit_price else None
        result = self.broker.place_order(
            symbol=request.symbol,
            side=request.side,
            order_type=request.order_type,
            qty=request.qty,
            price=limit_price,
            session=request.session,
        )

        if result["status"] != "ok":
            return self._build_rejected_response(request, f"Broker rejected: {result['message']}")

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
            trading_mode=self.trading_mode,
            status="PENDING",
            message="Order sent to broker.",
        )
        self.order_repo.create(order)
        self.audit.log("ORDER_CREATED", "order", str(order.id), {
            "symbol": order.symbol, "side": order.side, "order_type": order.order_type,
            "qty": float(order.qty), "broker_order_id": broker_order_id, "trading_mode": trading_mode,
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

        # 既存のローカルDB取得ロジック（デバッグ用）
        positions = self.position_repo.get_all()
        position_by_symbol = {p.symbol: p for p in positions}

        # PENDING注文も収集（未約定の注文数量を pending_qty に反映）
        pending_orders = self.order_repo.get_open_orders()
        pending_by_symbol: dict[str, int] = {}
        for o in pending_orders:
            delta = o.qty - o.filled_qty if o.side == "BUY" else -(o.qty - o.filled_qty)
            pending_by_symbol[o.symbol] = pending_by_symbol.get(o.symbol, 0) + delta

        all_symbols = list(set(list(position_by_symbol.keys()) + list(pending_by_symbol.keys())))
        price_map = self.broker.get_current_prices(all_symbols) if all_symbols else {}

        total_market_value = Decimal("0")
        pos_responses: list[PaperPositionResponse] = []

        for p in positions:
            sym = p.symbol
            pending = pending_by_symbol.get(sym, 0)
            current_price = Decimal(str(price_map[sym])) if sym in price_map else None

            if current_price is not None and current_price > 0:
                market_value = current_price * abs(p.qty)
                unrealized_pl = (current_price - p.avg_cost_price) * p.qty
                cost_abs = p.avg_cost_price * abs(p.qty)
                pl_ratio = unrealized_pl / cost_abs if cost_abs > 0 else Decimal("0")
                total_market_value += market_value
            else:
                market_value = None
                unrealized_pl = None
                pl_ratio = None

            pos_responses.append(PaperPositionResponse(
                id=p.id, symbol=sym, qty=p.qty,
                avg_cost_price=p.avg_cost_price, updated_at=p.updated_at,
                current_price=current_price,
                market_value=market_value,
                unrealized_pl=unrealized_pl,
                pl_ratio=pl_ratio,
                pending_qty=pending,
                auto_trade_enabled=bool(getattr(p, "auto_trade_enabled", True)),
            ))

        # 口座情報（cash + 口座レベルの値を取得）
        available_cash = Decimal("0")
        total_assets = None
        account_market_val = None
        account_unrealized_pl = None
        account = self.broker.get_account_information()
        if account.status == "ok" and account.funds:
            funds = account.funds[0]
            available_cash = self._safe_decimal(funds.get("available_cash") or funds.get("cash", 0) or 0) or Decimal("0")
            total_assets = self._safe_decimal(funds.get("total_assets"))
            account_market_val = self._safe_decimal(funds.get("market_val"))
            account_unrealized_pl = self._safe_decimal(funds.get("unrealized_pl"))

        pos_responses.sort(key=lambda p: p.symbol)

        return PaperPositionSummaryResponse(
            positions=pos_responses,
            total_market_value=total_market_value,
            available_cash=available_cash,
            total_assets=total_assets,
            account_market_val=account_market_val,
            account_unrealized_pl=account_unrealized_pl,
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

        if not pending:
            return results

        # 1回の order_list_query で当日注文をまとめて取得し、未決済注文の同期負荷を削減する。
        broker_rows = self.broker.sync_order_status()
        row_map: dict[str, dict] = {}
        if broker_rows and broker_rows[0].get("status") != "error":
            row_map = {str(row.get("order_id", "")): row for row in broker_rows if row.get("order_id")}

        for order in pending:
            if order.broker_order_id and row_map:
                row = row_map.get(order.broker_order_id)
                if row is not None:
                    self._apply_broker_row_to_order(order, row)
                else:
                    # 一括取得に見つからない場合のみ個別同期へフォールバックする。
                    self._sync_order_with_broker(order)
            elif order.broker_order_id:
                self._sync_order_with_broker(order)
            results.append(self._build_response(order))

        # ローカル注文は短期キャッシュとして扱い、終端状態の古い行を間引く。
        self.order_repo.prune_local_cache()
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
            "symbol": order.symbol, "side": order.side, "qty": float(order.qty),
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
        すべて moomoo 経由で実注文を発行し、DB だけを先に更新することはしない。

        Args:
            reason: 決済理由。

        Returns:
            決済結果のサマリ（closed_count, failed_count, closed_symbols）。
        """
        # moomoo から最新ポジションを直接取得（ローカルDB不使用）
        broker_resp = self.broker.get_positions()
        if broker_resp.status != "ok":
            return {"closed_count": 0, "failed_count": 0, "closed_symbols": [],
                    "message": f"Broker position fetch failed: {broker_resp.message}"}

        closed: list[str] = []
        failed: list[str] = []

        for bp in broker_resp.positions:
            symbol = str(bp.get("code", ""))
            qty = int(bp.get("qty", 0) or 0)
            cost = Decimal(str(bp.get("cost_price", 0) or 0))
            if qty == 0 or not symbol:
                continue

            if qty > 0:
                side = "SELL"
                order_qty = qty
            else:
                side = "BUY"
                order_qty = abs(qty)

            result = self.broker.place_order(
                symbol=symbol,
                side=side,
                order_type="MARKET",
                qty=order_qty,
            )
            if result["status"] != "ok":
                logger.error("Auto-close order REJECTED: %s %s qty=%s reason=%s",
                             symbol, side, order_qty, result.get("message", "unknown"))
                failed.append(symbol)
                continue

            broker_order_id = result["broker_order_id"]
            order = Order(
                symbol=symbol,
                side=side,
                order_type="MARKET",
                qty=order_qty,
                price=cost,
                broker_order_id=broker_order_id,
                trading_mode=self.trading_mode,
                strategy_name=f"Auto Close ({reason})",
                status="PENDING",
                message=f"Session close liquidation: {reason}.",
            )
            self.order_repo.create(order)
            self.audit.log("POSITION_CLOSED", "order", str(order.id), {
                "symbol": symbol, "qty": order_qty, "side": side, "reason": reason, "broker_order_id": broker_order_id,
            })

            self._sync_order_with_broker(order)
            if order.status in ("FILLED", "PARTIAL"):
                closed.append(symbol)
            else:
                failed.append(symbol)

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

    def sync_orders_full(self) -> OrderSyncResponse:
        """moomoo から全履歴注文を取得し、ローカルの orders テーブルを完全同期する。

        moomoo の history_order_list_query を正とし、全注文を moomoo の実データで上書きする。
        約定価格（dealt_avg_price）は moomoo の実際の約定価格を使用する。
        古いREJECTED注文は自動クリーンアップする。

        Returns:
            差分サマリを含む OrderSyncResponse。
        """
        # 古いREJECTED注文を削除（1日以上前のもの）
        cutoff = datetime.now(timezone.utc) - timedelta(days=1)
        self.order_repo.delete_old_rejected(cutoff)

        broker_resp = self.broker.get_orders(history=True)
        return self._sync_orders_from_broker(broker_resp)

    def sync_orders(self) -> OrderSyncResponse:
        """moomoo から当日注文を取得し、ローカルの orders テーブルと同期する。

        未登録の注文は新規作成、既存注文はステータス・約定数量を更新する。

        Returns:
            差分サマリを含む OrderSyncResponse。
        """
        broker_resp = self.broker.get_orders(history=False)
        return self._sync_orders_from_broker(broker_resp)

    def set_position_auto_trade(self, symbol: str, enabled: bool) -> PositionAutoTradeToggleResponse:
        """指定銘柄の自動売買対象フラグを更新する。

        Args:
            symbol: 対象銘柄コード。
            enabled: 自動売買対象に含める場合は True。

        Returns:
            更新結果。
        """
        normalized_symbol = (symbol or "").strip().upper()
        updated = self.position_repo.set_auto_trade_enabled(symbol=normalized_symbol, enabled=enabled)
        return PositionAutoTradeToggleResponse(
            symbol=updated.symbol,
            auto_trade_enabled=updated.auto_trade_enabled,
            message="Position auto-trade setting updated.",
        )

    def _sync_orders_from_broker(self, broker_resp) -> OrderSyncResponse:
        """moomoo の注文レスポンスをローカル orders テーブルに同期する内部メソッド。"""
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
            qty = Decimal(str(bo.get("qty", 0) or 0))
            price = float(bo.get("price", 0) or 0)
            dealt_qty = Decimal(str(bo.get("dealt_qty", 0) or 0))
            dealt_avg = float(bo.get("dealt_avg_price", 0) or 0)

            # moomoo の create_time は米国東部時間。そのまま ET として保持
            create_time_str = str(bo.get("create_time", ""))
            try:
                dt = datetime.strptime(create_time_str, "%Y-%m-%d %H:%M:%S.%f")
                et_tz = ZoneInfo("America/New_York")
                order_time = dt.replace(tzinfo=et_tz)
            except ValueError:
                logger.warning("create_time のパースに失敗: %s", create_time_str)
                order_time = None

            local = self.order_repo.find_by_broker_order_id(broker_order_id)
            if local is None:
                session = str(bo.get("session", ""))
                session_label = self._session_label(session)
                # moomoo の実約定価格を price に設定（BUY=買付原価、SELL=決済時の原価は後で補完）
                order_price = Decimal(str(dealt_avg)) if dealt_avg > 0 and side == "BUY" else None
                order = Order(
                    broker_order_id=broker_order_id,
                    symbol=symbol,
                    side=side,
                    order_type=order_type,
                    qty=qty,
                    price=order_price,
                    limit_price=Decimal(str(price)) if price > 0 else None,
                    filled_qty=dealt_qty,
                    filled_price=Decimal(str(dealt_avg)) if dealt_avg > 0 else None,
                    trading_mode=self.trading_mode,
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
                if local.status != internal_status or local.filled_qty != dealt_qty or (local.price is None and side == "BUY" and dealt_avg > 0):
                    prev = local.status
                    local.status = internal_status
                    local.filled_qty = dealt_qty
                    if dealt_avg > 0:
                        local.filled_price = Decimal(str(dealt_avg))
                        if side == "BUY" and local.price is None:
                            local.price = Decimal(str(dealt_avg))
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

        summary = OrderSyncResponse(
            status="ok",
            created=created,
            updated=updated,
            unchanged_count=unchanged,
            message=f"Synced {len(created)} created, {len(updated)} updated, {unchanged} unchanged.",
        )
        # 同期後に終端状態のローカルキャッシュを整理し、テーブル肥大化を防ぐ。
        self.order_repo.prune_local_cache()
        return summary

    # ------------------------------------------------------------------
    # private helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _safe_decimal(value: object) -> Decimal | None:
        """moomoo の戻り値を安全に Decimal へ変換する。

        NaN, Inf, 空文字, 変換不能な文字列は None を返す。

        Args:
            value: 変換元の値（float, str, int, None 等）。

        Returns:
            Decimal 値、または変換不能時は None。
        """
        if value is None:
            return None
        try:
            d = Decimal(str(value))
            if not d.is_finite():
                return None
            return d
        except Exception:
            return None

    def _get_broker_positions(self) -> PaperPositionSummaryResponse:
        """moomoo から直接ポジションと口座情報を取得し、moomooアプリと完全一致させる。

        - ポジション数量・取得単価: moomoo position_list_query（refresh_cache=True）
        - 現在価格: QUOTE 購読 + get_stock_quote（セッション別価格で24h対応）
        - 時価評価額・評価損益: 現在価格 × 数量 で計算（moomooアプリと同方式）
        - 本日損益: moomoo position_list_query の today_pl_val をそのまま使用
        - 口座情報: moomoo accinfo_query（refresh_cache=True）の total_assets,
          market_val, unrealized_pl, available_cash をそのまま使用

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
        auto_trade_disabled_symbols = self.position_repo.get_auto_trade_disabled_symbols()

        # ポジション一覧を構築（moomoo の nominal_price, market_val を正とする）
        pos_list: list[dict] = []
        for bp in broker_resp.positions:
            symbol = str(bp.get("code", ""))
            qty = int(bp.get("qty", 0) or 0)
            if qty == 0 or not symbol:
                continue
            nominal_price = self._safe_decimal(bp.get("nominal_price", 0) or 0)
            market_val_raw = self._safe_decimal(bp.get("market_val", 0) or 0)
            pos_list.append({
                "symbol": symbol,
                "qty": qty,
                "cost_price": Decimal(str(bp.get("cost_price", 0) or 0)),
                "nominal_price": nominal_price,
                "market_val": market_val_raw,
                "today_pl_val": self._safe_decimal(bp.get("today_pl_val", 0) or 0),
                "position_id": str(bp.get("position_id", symbol)),
            })

        pos_responses: list[PaperPositionResponse] = []
        total_market_value = Decimal("0")
        for p in pos_list:
            sym = p["symbol"]
            qty = p["qty"]
            cost = p["cost_price"]

            # 現在価格 = moomoo の nominal_price（moomooアプリと完全一致）
            current_price = p["nominal_price"]

            # 時価評価額 = moomoo の market_val を正とする
            market_value = p["market_val"]

            if current_price is not None and current_price > 0:
                if market_value is None or market_value == 0:
                    market_value = current_price * abs(qty)
                unrealized_pl = (current_price - cost) * qty
                pl_ratio = unrealized_pl / (cost * abs(qty)) if cost > 0 and qty != 0 else Decimal("0")
                total_market_value += market_value
            else:
                market_value = None
                unrealized_pl = None
                pl_ratio = None

            today_pl = p["today_pl_val"] if p["today_pl_val"] and p["today_pl_val"] != 0 else None

            pos_uuid = uuid.uuid5(uuid.NAMESPACE_OID, sym)
            pos_responses.append(PaperPositionResponse(
                id=pos_uuid,
                symbol=sym,
                qty=qty,
                avg_cost_price=cost,
                current_price=current_price,
                market_value=market_value,
                unrealized_pl=unrealized_pl,
                pl_ratio=pl_ratio,
                today_pl_val=today_pl,
                auto_trade_enabled=(sym not in auto_trade_disabled_symbols),
                updated_at=datetime.now(timezone.utc),
            ))

        # 口座情報（moomoo accinfo_query の値をそのまま使用）
        available_cash = Decimal("0")
        total_assets = None
        account_market_val = None
        account_unrealized_pl = None
        account = self.broker.get_account_information()
        if account.status == "ok" and account.funds:
            funds = account.funds[0]
            available_cash = self._safe_decimal(funds.get("available_cash") or funds.get("cash", 0) or 0) or Decimal("0")
            total_assets = self._safe_decimal(funds.get("total_assets"))
            account_market_val = self._safe_decimal(funds.get("market_val"))
            account_unrealized_pl = self._safe_decimal(funds.get("unrealized_pl"))

        pos_responses.sort(key=lambda p: p.symbol)

        return PaperPositionSummaryResponse(
            positions=pos_responses,
            total_market_value=total_market_value,
            available_cash=available_cash,
            total_assets=total_assets,
            account_market_val=account_market_val,
            account_unrealized_pl=account_unrealized_pl,
            message="ok",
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
            qty = Decimal(str(bo.get("qty", 0) or 0))
            price = float(bo.get("price", 0) or 0)
            dealt_qty = Decimal(str(bo.get("dealt_qty", 0) or 0))
            dealt_avg = float(bo.get("dealt_avg_price", 0) or 0)

            # moomoo の create_time は米国東部時間。そのまま ET として保持
            create_time_str = str(bo.get("create_time", ""))
            try:
                dt = datetime.strptime(create_time_str, "%Y-%m-%d %H:%M:%S.%f")
                et_tz = ZoneInfo("America/New_York")
                order_time = dt.replace(tzinfo=et_tz)
            except ValueError:
                logger.warning("create_time のパースに失敗: %s", create_time_str)
                order_time = None

            # ローカルDBに存在すればそのUUIDを、なければbroker_order_idから生成
            local = self.order_repo.find_by_broker_order_id(broker_order_id)
            order_uuid = local.id if local else uuid.uuid5(uuid.NAMESPACE_OID, broker_order_id)

            session = str(bo.get("session", ""))
            session_label = self._session_label(session)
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

    @staticmethod
    def _session_label(session: str) -> str:
        """注文セッションを表示ラベルへ変換する。

        moomoo 表示に合わせ、ETH は「立会+市場前•後」として扱う。

        Args:
            session: moomoo のセッション値（RTH/ETH/ALL/NONE）。

        Returns:
            UI 表示用のセッションラベル。
        """
        normalized = (session or "").upper()
        if normalized == "RTH":
            return "立会"
        if normalized == "ALL":
            return "全セッション"
        if normalized == "ETH":
            return "立会+市場前•後"
        if normalized == "NONE":
            return "指定なし"
        return session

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

        self._apply_broker_row_to_order(order, rows[0])

    def _apply_broker_row_to_order(self, order: Order, row: dict) -> None:
        """ブローカー注文行の内容を Order に反映し、必要ならポジションを更新する。

        Args:
            order: 更新対象のローカル注文。
            row: moomoo から返却された注文行。
        """
        moomoo_status = str(row.get("order_status", ""))
        internal_status = self._STATUS_MAP.get(moomoo_status, "PENDING")

        # 既に同じ状態ならスキップ
        dealt_qty_broker = Decimal(str(row.get("dealt_qty", 0) or 0))
        if internal_status == order.status and order.filled_qty == dealt_qty_broker:
            return

        previous_status = order.status
        order.status = internal_status

        # 約定数量・価格を更新
        dealt_avg = float(row.get("dealt_avg_price", 0) or 0)

        if dealt_qty_broker > 0 and dealt_qty_broker != order.filled_qty:
            new_filled = dealt_qty_broker - order.filled_qty
            order.filled_qty = dealt_qty_broker
            order.filled_price = Decimal(str(dealt_avg)) if dealt_avg > 0 else order.filled_price

            # 注文の原価をポジションから設定（SELL=買い決済, BUY=空売り買戻し）
            if order.price is None or order.price == 0:
                pos = self.position_repo.get_by_symbol(order.symbol)
                if pos is not None and pos.avg_cost_price is not None and pos.avg_cost_price > 0:
                    order.price = pos.avg_cost_price

            qty_delta = new_filled if order.side == "BUY" else -new_filled
            self.position_repo.upsert(order.symbol, int(qty_delta), Decimal(str(dealt_avg)))

        order.message = f"Broker status: {moomoo_status}"

        if internal_status in ("FILLED", "PARTIAL") and previous_status != internal_status:
            event_type = "ORDER_FILLED" if internal_status == "FILLED" else "ORDER_PARTIAL"
            self.audit.log(event_type, "order", str(order.id), {
                "symbol": order.symbol, "side": order.side,
                "filled_qty": float(order.filled_qty), "total_qty": float(order.qty), "fill_price": float(dealt_avg) if dealt_avg else None,
                "broker_status": moomoo_status,
            })
            self.notification.notify(
                NotificationEvent.ORDER_FILLED,
                f"{order.symbol} {order.side} {order.filled_qty}/{order.qty} @ {dealt_avg}",
                {"symbol": order.symbol, "side": order.side, "qty": order.filled_qty, "total_qty": order.qty, "price": dealt_avg},
            )

        self.order_repo.update(order)

    def _fetch_prices(self, symbol: str) -> tuple[float, float | None, float | None]:
        """BrokerService から指定銘柄の現在価格を取得する。

        get_stock_quote を使い、市場セッション（通常・プレマーケット・アフター）に
        応じた最適な価格を返す。

        Args:
            symbol: 銘柄コード。

        Returns:
            (current_price, bid_price, ask_price) のタプル。
            取得失敗時は (0.0, None, None)。
        """
        if self.runtime_snapshot and self.runtime_snapshot.price_by_symbol:
            snapshot_price = self.runtime_snapshot.price_by_symbol.get(symbol, 0.0)
            if snapshot_price > 0:
                return snapshot_price, None, None
        prices = self.broker.get_current_prices([symbol])
        current = prices.get(symbol, 0.0)
        return current, None, None

    def _fetch_available_cash(self) -> float:
        """BrokerService から口座の利用可能資金を取得する。

        Returns:
            利用可能資金。取得失敗時は 0.0。
        """
        if self.runtime_snapshot and self.runtime_snapshot.available_cash is not None:
            return self.runtime_snapshot.available_cash
        account = self.broker.get_account_information()
        if account.status == "ok" and account.funds:
            funds = account.funds[0]
            raw = funds.get("available_cash") or funds.get("cash", 0) or 0
            try:
                return float(raw)
            except (ValueError, TypeError):
                return 0.0
        return 0.0

    def _fetch_market_value(self) -> Decimal:
        """BrokerService から口座の時価総額を取得する。

        Returns:
            時価総額。取得失敗時は Decimal("0")。
        """
        account = self.broker.get_account_information()
        if account.status == "ok" and account.funds:
            funds = account.funds[0]
            return self._safe_decimal(funds.get("market_val") or funds.get("market_value", 0) or 0) or Decimal("0")
        return Decimal("0")

    @staticmethod
    def _build_rejected_response(request: PaperOrderRequest, message: str) -> PaperOrderResponse:
        """DB保存せずに REJECTED 応答を返す。

        Args:
            request: 元の注文リクエスト。
            message: リジェクト理由。

        Returns:
            REJECTED 状態の PaperOrderResponse。
        """
        return PaperOrderResponse(
            id=uuid.uuid4(),
            symbol=request.symbol,
            side=request.side,
            order_type=request.order_type,
            qty=request.qty,
            limit_price=request.limit_price,
            broker_order_id=None,
            idempotency_key=request.idempotency_key,
            strategy_name=request.strategy_name,
            filled_qty=0,
            filled_price=None,
            status="REJECTED",
            message=message,
            confirmation_required=False,
            created_at=datetime.now(timezone.utc),
            updated_at=datetime.now(timezone.utc),
        )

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
