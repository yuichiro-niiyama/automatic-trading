"""リスク管理サービス。

損切・利確の監視、日次最大損失制御、緊急停止を担当する。
"""

from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace

from sqlalchemy import or_
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.models.order import Order
from app.repositories.bot_setting_repository import BotSettingRepository
from app.repositories.system_setting_repository import SystemSettingRepository
from app.repositories.order_repository import OrderRepository
from app.repositories.paper_position_repository import PaperPositionRepository
from app.repositories.risk_state_repository import RiskStateRepository
from app.services.audit_service import AuditService
from app.services.broker_service import BrokerService
from app.services.moomoo_client import MoomooClient
from app.services.trading_profile import TradingProfile
from app.services.cache_service import setting_cache
from app.services.notification_service import NotificationEvent, NotificationService


@dataclass
class RiskCheckResult:
    """リスクチェックの結果。"""

    passed: bool
    message: str
    stop_loss_hits: list[dict[str, object]] = field(default_factory=list)
    take_profit_hits: list[dict[str, object]] = field(default_factory=list)
    daily_realized_pl: Decimal = Decimal("0")
    max_daily_loss: Decimal = Decimal("0")
    emergency_stop_active: bool = False


@dataclass
class EmergencyStopResult:
    """緊急停止の実行結果。"""

    activated: bool
    message: str
    closed_positions: list[str] = field(default_factory=list)


@dataclass
class RuntimeRiskSnapshot:
    """同一サイクル内で共有するブローカースナップショット。"""

    broker_positions: list[dict] | None = None
    total_assets: Decimal | None = None
    excluded_symbols: set[str] | None = None


class RiskService:
    """紙取引のリスク管理を担当するサービス。"""

    def __init__(
        self,
        db: Session,
        settings: Settings,
        broker: BrokerService | None = None,
        runtime_snapshot: RuntimeRiskSnapshot | None = None,
    ) -> None:
        """
        Args:
            db: SQLAlchemy セッション。
            settings: アプリケーション設定。
            broker: 共有利用する BrokerService。未指定時は新規生成。
            runtime_snapshot: 同一サイクル内で共有する broker データ。
        """
        self.db = db
        self.settings = settings
        self.bot_setting_repo = BotSettingRepository(db)
        self.system_setting_repo = SystemSettingRepository(db)
        system_setting = self.system_setting_repo.get_latest()
        self.trading_mode = system_setting.trading_mode
        self.position_repo = PaperPositionRepository(db, trading_mode=self.trading_mode)
        self.order_repo = OrderRepository(db)
        self.risk_state_repo = RiskStateRepository(db)
        self.audit = AuditService(db)
        if broker:
            self.broker = broker
        else:
            client = MoomooClient(settings.moomoo_opend_host, settings.moomoo_opend_port)
            profile = TradingProfile.create(client, settings, db_system=system_setting)
            self.broker = BrokerService(client, profile)
        self.notification = NotificationService()
        self.runtime_snapshot = runtime_snapshot

    # ------------------------------------------------------------------
    # moomoo 直参照ヘルパー
    # ------------------------------------------------------------------

    def _fetch_broker_positions(self) -> list[SimpleNamespace]:
        """moomoo から最新ポジションを取得し、SimpleNamespace のリストで返す。

        moomoo の position_list_query（refresh_cache=True）を正とし、
        ローカルDBの paper_positions は参照しない。

        Returns:
            ポジション情報オブジェクトのリスト。各要素は symbol, qty, avg_cost_price,
            nominal_price, position_id 属性を持つ。
        """
        broker_rows: list[dict]
        if self.runtime_snapshot is not None and self.runtime_snapshot.broker_positions is not None:
            broker_rows = self.runtime_snapshot.broker_positions
        else:
            resp = self.broker.get_positions()
            if resp.status != "ok":
                return []
            broker_rows = resp.positions

        result: list[SimpleNamespace] = []
        for bp in broker_rows:
            qty = int(bp.get("qty", 0) or 0)
            if qty == 0:
                continue
            nominal = float(bp.get("nominal_price", 0) or 0)
            result.append(SimpleNamespace(
                symbol=str(bp.get("code", "")),
                qty=qty,
                avg_cost_price=Decimal(str(bp.get("cost_price", 0) or 0)),
                nominal_price=nominal if nominal > 0 else 0.0,
                position_id=str(bp.get("position_id", bp.get("code", ""))),
            ))
        return result

    # ------------------------------------------------------------------
    # 緊急停止
    # ------------------------------------------------------------------

    def activate_emergency_stop(self, reason: str) -> EmergencyStopResult:
        """緊急停止を有効化し、全ポジションを成行決済する。

        Args:
            reason: 停止理由。

        Returns:
            実行結果（クローズされたポジション一覧を含む）。
        """
        state = self.risk_state_repo.get_current()
        if state.emergency_stop_active:
            return EmergencyStopResult(activated=False, message="Emergency stop is already active.")

        state.emergency_stop_active = True
        state.emergency_stop_reason = reason
        self.risk_state_repo.update(state)
        setting_cache.invalidate("risk_state")

        self.audit.log("EMERGENCY_STOP_ACTIVATED", "risk_state", str(state.id), {"reason": reason})
        self.notification.notify(
            NotificationEvent.EMERGENCY_STOP_ACTIVATED,
            f"Emergency stop activated: {reason}",
            {"reason": reason},
        )

        # 全ポジションを成行でクローズ（moomoo 直参照、nominal_price 使用）
        closed: list[str] = []
        positions = self._fetch_broker_positions()
        for pos in positions:
            current_price = pos.nominal_price
            if current_price <= 0:
                continue
            order = self._create_close_order(pos, current_price)
            if order.status == "FILLED":
                closed.append(pos.symbol)

        return EmergencyStopResult(
            activated=True,
            message=f"Emergency stop activated: {reason}",
            closed_positions=closed,
        )

    def deactivate_emergency_stop(self) -> EmergencyStopResult:
        """緊急停止を解除する。

        Returns:
            実行結果。
        """
        state = self.risk_state_repo.get_current()
        if not state.emergency_stop_active:
            return EmergencyStopResult(activated=False, message="Emergency stop is not active.")
        state.emergency_stop_active = False
        state.emergency_stop_reason = None
        self.risk_state_repo.update(state)
        setting_cache.invalidate("risk_state")
        self.audit.log("EMERGENCY_STOP_DEACTIVATED", "risk_state", str(state.id))
        return EmergencyStopResult(activated=False, message="Emergency stop deactivated.")

    def is_emergency_stop_active(self) -> bool:
        """緊急停止が有効かを返す。

        Returns:
            緊急停止中なら True。
        """
        return self.risk_state_repo.get_current().emergency_stop_active

    # ------------------------------------------------------------------
    # リスクチェック（注文前）
    # ------------------------------------------------------------------

    def check_before_order(
        self, symbol: str = "", investment_amount: Decimal = Decimal("0")
    ) -> RiskCheckResult:
        """注文発行前のリスクチェック。

        緊急停止中、日次損失上限超過、ポジション数上限、資金配分上限を検証する。

        Args:
            symbol: 発注対象銘柄（ポジション数・資金配分チェック用）。
            investment_amount: 想定投資額（資金配分チェック用）。

        Returns:
            RiskCheckResult。
        """
        state = self.risk_state_repo.get_current()
        bot_setting = self.bot_setting_repo.get_latest()

        max_daily_loss = bot_setting.max_daily_loss if bot_setting else Decimal("0")
        daily_pl = self._compute_daily_realized_pl()

        if state.emergency_stop_active:
            return RiskCheckResult(
                passed=False,
                message=f"Emergency stop active: {state.emergency_stop_reason or 'no reason given'}",
                daily_realized_pl=daily_pl,
                max_daily_loss=max_daily_loss,
                emergency_stop_active=True,
            )

        if max_daily_loss > 0 and daily_pl <= -max_daily_loss:
            return RiskCheckResult(
                passed=False,
                message=f"Daily loss limit exceeded: PL {daily_pl}, limit -{max_daily_loss}",
                daily_realized_pl=daily_pl,
                max_daily_loss=max_daily_loss,
                emergency_stop_active=False,
            )

        result = self._check_position_limit(symbol)
        if result is not None:
            return result

        result = self._check_capital_allocation(symbol, investment_amount)
        if result is not None:
            return result

        return RiskCheckResult(
            passed=True,
            message="ok",
            daily_realized_pl=daily_pl,
            max_daily_loss=max_daily_loss,
            emergency_stop_active=False,
        )

    # ------------------------------------------------------------------
    # 損切・利確チェック（ポジション監視用）
    # ------------------------------------------------------------------

    def evaluate_positions(self) -> RiskCheckResult:
        """全保有ポジションを現在価格で評価し、損切・利確判定を行う。

        買いポジション（qty>0）と空売りポジション（qty<0）で
        異なる損切・利確ライン（stop_loss_pct / stop_loss_pct_short 等）を適用する。
        閾値に達したポジションは自動で成行決済注文を生成する。

        Returns:
            チェック結果。stop_loss_hits / take_profit_hits にヒット一覧、
            daily_realized_pl に本日の実現損益、emergency_stop_active に緊急停止状態を含む。
        """
        bot_setting = self.bot_setting_repo.get_latest()
        tp_long = float(bot_setting.take_profit_pct) if bot_setting else 0.0
        sl_long = float(bot_setting.stop_loss_pct) if bot_setting else 0.0
        tp_short = float(bot_setting.take_profit_pct_short) if bot_setting else 0.0
        sl_short = float(bot_setting.stop_loss_pct_short) if bot_setting else 0.0

        positions = self._fetch_broker_positions()  # moomoo 直参照（nominal_price 含む）
        excluded_symbols = self.runtime_snapshot.excluded_symbols if self.runtime_snapshot else None
        if excluded_symbols is None:
            excluded_symbols = self.position_repo.get_auto_trade_disabled_symbols()
        stop_loss_hits: list[dict[str, object]] = []
        take_profit_hits: list[dict[str, object]] = []

        for pos in positions:
            if excluded_symbols and pos.symbol in excluded_symbols:
                continue

            # moomoo の nominal_price を現在価格として使用
            current_price = pos.nominal_price
            if current_price <= 0:
                continue

            cost = float(pos.avg_cost_price)

            if pos.qty > 0:
                # 買いポジション: 価格上昇で利益
                change_pct = (current_price - cost) / cost * 100
                sl_pct = sl_long
                tp_pct = tp_long
                pos_type = "long"
            else:
                # 空売りポジション: 価格下落で利益（change_pct の符号を反転）
                change_pct = (cost - current_price) / cost * 100
                sl_pct = sl_short
                tp_pct = tp_short
                pos_type = "short"

            if sl_pct > 0 and change_pct <= -sl_pct:
                self._recycle_pending_close_order(pos.symbol, current_price)
                if self._has_pending_close(pos.symbol) or self._has_recent_rejected_close(pos.symbol):
                    continue
                close_order = self._create_close_order(pos, current_price, f"Stop Loss ({round(change_pct, 1)}%)")
                if close_order.status in {"PENDING", "PARTIAL", "FILLED"}:
                    stop_loss_hits.append({
                        "symbol": pos.symbol, "qty": abs(pos.qty), "pos_type": pos_type,
                        "cost": float(pos.avg_cost_price), "current": current_price,
                        "change_pct": round(change_pct, 2), "threshold_pct": sl_pct,
                    })
                    self.audit.log("STOP_LOSS_TRIGGERED", "position", pos.position_id, {
                        "symbol": pos.symbol, "qty": pos.qty, "pos_type": pos_type,
                        "price": current_price, "change_pct": round(change_pct, 2),
                    })
                    self.notification.notify(
                        NotificationEvent.STOP_LOSS_TRIGGERED,
                        f"Stop loss [{pos_type}]: {pos.symbol} {abs(pos.qty)}株 @ {current_price} ({round(change_pct, 2)}%)",
                        {"symbol": pos.symbol, "qty": abs(pos.qty), "pos_type": pos_type, "price": current_price},
                    )
            elif tp_pct > 0 and change_pct >= tp_pct:
                self._recycle_pending_close_order(pos.symbol, current_price)
                if self._has_pending_close(pos.symbol) or self._has_recent_rejected_close(pos.symbol):
                    continue
                close_order = self._create_close_order(pos, current_price, f"Take Profit (+{round(change_pct, 1)}%)")
                if close_order.status in {"PENDING", "PARTIAL", "FILLED"}:
                    take_profit_hits.append({
                        "symbol": pos.symbol, "qty": abs(pos.qty), "pos_type": pos_type,
                        "cost": float(pos.avg_cost_price), "current": current_price,
                        "change_pct": round(change_pct, 2), "threshold_pct": tp_pct,
                    })
                    self.audit.log("TAKE_PROFIT_TRIGGERED", "position", pos.position_id, {
                        "symbol": pos.symbol, "qty": pos.qty, "pos_type": pos_type,
                        "price": current_price, "change_pct": round(change_pct, 2),
                    })
                    self.notification.notify(
                        NotificationEvent.TAKE_PROFIT_TRIGGERED,
                        f"Take profit [{pos_type}]: {pos.symbol} {abs(pos.qty)}株 @ {current_price} (+{round(change_pct, 2)}%)",
                        {"symbol": pos.symbol, "qty": abs(pos.qty), "pos_type": pos_type, "price": current_price},
                    )

        daily_pl = self._compute_daily_realized_pl()
        max_daily_loss = bot_setting.max_daily_loss if bot_setting else Decimal("0")
        emergency = self.risk_state_repo.get_current().emergency_stop_active

        msg = "No SL/TP hits."
        if stop_loss_hits:
            msg = f"Stop loss triggered for: {[h['symbol'] for h in stop_loss_hits]}"
        if take_profit_hits:
            msg = f"Take profit triggered for: {[h['symbol'] for h in take_profit_hits]}"

        return RiskCheckResult(
            passed=len(stop_loss_hits) == 0,
            message=msg,
            stop_loss_hits=stop_loss_hits,
            take_profit_hits=take_profit_hits,
            daily_realized_pl=daily_pl,
            max_daily_loss=max_daily_loss,
            emergency_stop_active=emergency,
        )

    # ------------------------------------------------------------------
    # private helpers
    # ------------------------------------------------------------------

    def _check_position_limit(self, symbol: str) -> RiskCheckResult | None:
        """ポジション数上限をチェックする。

        新規銘柄のエントリー時に、同時保有ポジション数（買い・空売りとも）が
        上限に達していないか確認する。既存ポジションがある銘柄への追加注文はカウントしない。

        Args:
            symbol: 発注対象銘柄。

        Returns:
            チェック失敗時は RiskCheckResult、問題なければ None。
        """
        bot_setting = self.bot_setting_repo.get_latest()
        max_positions = bot_setting.max_positions if bot_setting else 0
        if max_positions <= 0:
            return None

        broker_positions = self._fetch_broker_positions()  # moomoo 直参照
        existing = next((p for p in broker_positions if p.symbol == symbol), None)
        if existing is not None:
            return None  # 既存ポジション（買い・空売りとも）への追加は制限しない

        current_count = len(broker_positions)
        if current_count >= max_positions:
            return RiskCheckResult(
                passed=False,
                message=f"Position limit reached: {current_count}/{max_positions}",
                emergency_stop_active=False,
            )
        return None

    def _check_capital_allocation(
        self, symbol: str, investment_amount: Decimal
    ) -> RiskCheckResult | None:
        """資金配分上限をチェックする。

        1銘柄への投資額が総資産に対する割合上限を超えていないか確認する。

        Args:
            symbol: 発注対象銘柄。
            investment_amount: 想定投資額。

        Returns:
            チェック失敗時は RiskCheckResult、問題なければ None。
        """
        bot_setting = self.bot_setting_repo.get_latest()
        max_pct = bot_setting.max_capital_per_symbol_pct if bot_setting else Decimal("0")
        if max_pct <= 0 or investment_amount <= 0:
            return None

        total_asset = self._estimate_total_asset()
        if total_asset <= 0:
            return None

        alloc_pct = investment_amount / total_asset * 100
        if Decimal(str(alloc_pct)) > max_pct:
            return RiskCheckResult(
                passed=False,
                message=(
                    f"Capital allocation exceeded for {symbol}: "
                    f"{round(float(alloc_pct), 1)}% > {max_pct}%"
                ),
                emergency_stop_active=False,
            )
        return None

    def _estimate_total_asset(self) -> Decimal:
        """moomoo 口座情報の total_assets をそのまま返す。

        moomoo の accinfo_query（refresh_cache=True）を正とし、
        手動計算（現金＋時価総額）は行わない。

        Returns:
            moomoo が算出した総資産額。
        """
        if self.runtime_snapshot is not None and self.runtime_snapshot.total_assets is not None:
            return self.runtime_snapshot.total_assets
        try:
            account = self.broker.get_account_information()
            if account.status == "ok" and account.funds:
                return Decimal(str(account.funds[0].get("total_assets", 0)))
        except Exception:
            pass
        return Decimal("0")

    # 米国市場の取引日: プレマーケット開始(4:00 ET) を区切りとする
    # サマータイム: 3月第2日曜〜11月第1日曜は EDT(UTC-4), それ以外は EST(UTC-5)

    @classmethod
    def _et_offset_hours(cls) -> int:
        """米国東部時間のUTCオフセット時間を返す（EDT=4, EST=5）。"""
        from zoneinfo import ZoneInfo
        et = datetime.now(timezone.utc).astimezone(ZoneInfo("America/New_York"))
        return int(et.utcoffset().total_seconds() // 3600)

    @classmethod
    def _market_day_start(cls) -> datetime:
        """直近の取引日開始（ET 4:00）をUTCで返す。

        Returns:
            ET 4:00 のUTC時刻。現在時刻が4:00 ET以前なら前日扱い。
        """
        from zoneinfo import ZoneInfo
        et = datetime.now(timezone.utc).astimezone(ZoneInfo("America/New_York"))
        offset = cls._et_offset_hours()
        today_start_et = et.replace(hour=4, minute=0, second=0, microsecond=0)
        if et < today_start_et:
            today_start_et -= timedelta(days=1)
        return (today_start_et + timedelta(hours=offset)).replace(tzinfo=timezone.utc)

    def _has_pending_close(self, symbol: str) -> bool:
        """指定銘柄に未決済のリスク決済注文が既に存在するか。

        Args:
            symbol: 確認する銘柄コード。

        Returns:
            既存のリスク決済注文（PENDING/PARTIAL）があれば True。
        """
        return self.db.query(Order).filter(
            Order.symbol == symbol,
            Order.status.in_(("PENDING", "PARTIAL")),
            Order.trading_mode == self.trading_mode,
            or_(
                Order.strategy_name.like("Stop Loss%"),
                Order.strategy_name.like("Take Profit%"),
                Order.strategy_name == "Risk Close",
            ),
        ).count() > 0

    def _has_recent_rejected_close(self, symbol: str, cooldown_seconds: int = 120) -> bool:
        """直近で同銘柄の REJECTED リスク決済注文があるかを返す。

        Args:
            symbol: 確認する銘柄コード。
            cooldown_seconds: REJECTED 判定のクールダウン秒数。

        Returns:
            クールダウン期間内の REJECTED リスク決済注文があれば True。
        """
        cutoff = datetime.now(timezone.utc) - timedelta(seconds=cooldown_seconds)
        return self.db.query(Order).filter(
            Order.symbol == symbol,
            Order.status == "REJECTED",
            Order.trading_mode == self.trading_mode,
            Order.updated_at >= cutoff,
            or_(
                Order.strategy_name.like("Stop Loss%"),
                Order.strategy_name.like("Take Profit%"),
                Order.strategy_name == "Risk Close",
            ),
        ).count() > 0

    def _compute_daily_realized_pl(self) -> Decimal:
        """本取引日に約定した売り注文から実現損益を概算する。取引日は ET 4:00 区切り。

        Returns:
            本取引日の実現損益（概算）。
        """
        today_start = self._market_day_start()
        filled_orders = self.db.query(Order).filter(
            Order.status == "FILLED",
            Order.updated_at >= today_start,
            Order.side == "SELL",
            Order.trading_mode == self.trading_mode,
        ).all()

        pl = Decimal("0")
        for o in filled_orders:
            if o.filled_price is not None and o.price is not None and o.price > 0:
                pl += (o.filled_price - o.price) * o.filled_qty
        return pl

    def _create_close_order(self, pos: SimpleNamespace, current_price: float, label: str = "Risk Close") -> Order:
        """ポジション決済の成行注文を moomoo 経由で発行する。

        買いポジション（qty>0）は SELL、空売り（qty<0）は BUY で決済する。

        Args:
            pos: 決済するポジション（SimpleNamespace）。
            current_price: 現在価格。
            label: 注文の戦略名として記録されるラベル。

        Returns:
            作成された Order。
        """
        if pos.qty > 0:
            side = "SELL"
            qty = pos.qty
            qty_delta_sign = -1  # 買い決済は数量を減らす
        else:
            side = "BUY"
            qty = abs(pos.qty)
            qty_delta_sign = 1  # 空売り決済は数量を増やす（マイナスを減らす）

        order_type, limit_price, session, unsupported_eth = self._resolve_close_order_params(current_price)
        if unsupported_eth:
            order = Order(
                symbol=pos.symbol,
                side=side,
                order_type="MARKET",
                qty=qty,
                price=pos.avg_cost_price,
                trading_mode=self.trading_mode,
                strategy_name=label,
                status="REJECTED",
                message="Broker rejected: paper account does not support ETH stop-loss/take-profit close.",
            )
            self.order_repo.create(order)
            return order

        result = self.broker.place_order(
            symbol=pos.symbol,
            side=side,
            order_type=order_type,
            qty=qty,
            price=limit_price,
            session=session,
        )
        if result["status"] != "ok":
            order = Order(
                symbol=pos.symbol,
                side=side,
                order_type=order_type,
                qty=qty,
                price=pos.avg_cost_price,
                trading_mode=self.trading_mode,
                strategy_name=label,
                status="REJECTED",
                message=f"Broker rejected: {result['message']}",
            )
            self.order_repo.create(order)
            return order

        order = Order(
            symbol=pos.symbol,
            side=side,
            order_type=order_type,
            qty=qty,
            price=pos.avg_cost_price,
            broker_order_id=result["broker_order_id"],
            trading_mode=self.trading_mode,
            strategy_name=label,
            status="PENDING",
            message="Risk management close.",
        )
        self.order_repo.create(order)

        # moomoo からステータス同期
        rows = self.broker.sync_order_status(broker_order_id=result["broker_order_id"])
        if rows and rows[0].get("status") != "error":
            row = rows[0]
            dealt_qty = int(row.get("dealt_qty", 0) or 0)
            dealt_avg = float(row.get("dealt_avg_price", 0) or 0)
            moomoo_status = str(row.get("order_status", ""))

            if dealt_qty > 0:
                order.filled_qty = dealt_qty
                order.filled_price = Decimal(str(dealt_avg)) if dealt_avg > 0 else order.filled_price
                order.status = "FILLED" if moomoo_status == "FILLED_ALL" else "PARTIAL"
                order.message = f"Broker status: {moomoo_status}"

                # 決済の upsert: 買い決済は qty_delta 負、空売り決済は qty_delta 正
                filled_qty_delta = dealt_qty * qty_delta_sign
                self.position_repo.upsert(order.symbol, filled_qty_delta, Decimal(str(dealt_avg)))
            else:
                order.message = f"Broker status: {moomoo_status}"

        self.order_repo.update(order)
        return order

    def _resolve_close_order_params(self, current_price: float) -> tuple[str, float | None, str | None, bool]:
        """現在セッションに応じた決済注文パラメータを返す。

        Args:
            current_price: 現在価格。

        Returns:
            (order_type, limit_price, session, unsupported_eth)。
            unsupported_eth=True の場合は ETH 決済非対応を表す。
        """
        if self.trading_mode == "paper" and self._is_eth_session_now():
            if self.broker.supports_us_margin_paper_eth():
                return "NORMAL", (current_price if current_price > 0 else None), "ETH", False
            return "MARKET", None, None, True
        return "MARKET", None, None, False

    def _recycle_pending_close_order(self, symbol: str, current_price: float) -> None:
        """セッション不整合や価格乖離のある未約定リスク決済注文を取消する。

        Args:
            symbol: 対象銘柄コード。
            current_price: 現在価格。
        """
        order = self.db.query(Order).filter(
            Order.symbol == symbol,
            Order.status.in_(("PENDING", "PARTIAL")),
            Order.trading_mode == self.trading_mode,
            or_(
                Order.strategy_name.like("Stop Loss%"),
                Order.strategy_name.like("Take Profit%"),
                Order.strategy_name == "Risk Close",
            ),
        ).order_by(Order.updated_at.desc()).first()
        if order is None:
            return

        desired_order_type, desired_limit_price, _session, unsupported_eth = self._resolve_close_order_params(current_price)
        if unsupported_eth:
            return

        should_replace = desired_order_type != order.order_type
        if not should_replace and desired_order_type == "NORMAL" and current_price > 0:
            existing_limit = float(order.limit_price) if order.limit_price is not None else 0.0
            if existing_limit <= 0:
                should_replace = True
            else:
                diff_ratio = abs(existing_limit - current_price) / current_price
                should_replace = diff_ratio >= 0.002

        if not should_replace:
            return

        if order.broker_order_id:
            cancel = self.broker.cancel_order(order.broker_order_id)
            if cancel.get("status") != "ok":
                return

        order.status = "CANCELED"
        order.message = "Canceled stale risk close order for session/price refresh."
        self.order_repo.update(order)

    @staticmethod
    def _is_eth_session_now() -> bool:
        """現在が米国拡張時間（ETH: 4:00-9:30 / 16:00-20:00 ET）かを返す。

        Returns:
            ETH セッション中であれば True。
        """
        from zoneinfo import ZoneInfo

        et = datetime.now(timezone.utc).astimezone(ZoneInfo("America/New_York"))
        if et.weekday() >= 5:
            return False
        total = et.hour * 60 + et.minute
        in_pre = 4 * 60 <= total < 9 * 60 + 30
        in_after = 16 * 60 <= total < 20 * 60
        return in_pre or in_after
