"""損切・利確のポジション評価。RiskService から切り出した。"""

from __future__ import annotations

from decimal import Decimal
from typing import TYPE_CHECKING

from app.services.trading import entry_attribution
from app.services.analytics.service import TradeAnalyticsService
from app.infrastructure.notification import NotificationEvent
from app.services.trading.risk import RiskCheckResult

if TYPE_CHECKING:
    from app.services.trading.risk import RiskService


class PositionRiskEvaluator:
    """全ポジションの損切・利確判定と記録を担当する。"""

    def __init__(self, service: "RiskService") -> None:
        """Args:
            service: 親 RiskService。
        """
        self._svc = service

    def evaluate_positions(self) -> RiskCheckResult:
        """全保有ポジションを現在価格で評価し、損切・利確判定を行う。

        買いポジション（qty>0）と空売りポジション（qty<0）で
        異なる損切・利確ライン（stop_loss_pct / stop_loss_pct_short 等）を適用する。
        閾値に達したポジションは自動で成行決済注文を生成する。

        Returns:
            チェック結果。stop_loss_hits / take_profit_hits にヒット一覧、
            daily_realized_pl に本日の実現損益、emergency_stop_active に緊急停止状態を含む。
        """
        bot_setting = self._svc.bot_setting_repo.get_latest()
        tp_long = float(bot_setting.take_profit_pct) if bot_setting else 0.0
        sl_long = float(bot_setting.stop_loss_pct) if bot_setting else 0.0
        tp_short = float(bot_setting.take_profit_pct_short) if bot_setting else 0.0
        sl_short = float(bot_setting.stop_loss_pct_short) if bot_setting else 0.0

        positions = self._svc._fetch_broker_positions()  # moomoo 直参照（nominal_price 含む）
        excluded_symbols = self._svc.runtime_snapshot.excluded_symbols if self._svc.runtime_snapshot else None
        if excluded_symbols is None:
            excluded_symbols = self._svc.position_repo.get_auto_trade_disabled_symbols()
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
                # 損切閾値到達: 古い指値をリサイクルしてから決済注文
                self._svc._recycle_pending_close_order(pos.symbol, current_price)
                if self._svc._has_pending_close(pos.symbol) or self._svc._has_recent_rejected_close(pos.symbol):
                    continue
                close_order = self._svc._create_close_order(pos, current_price, f"Stop Loss ({round(change_pct, 1)}%)")
                if close_order.status in {"PENDING", "PARTIAL", "FILLED"}:
                    stop_loss_hits.append({
                        "symbol": pos.symbol, "qty": abs(pos.qty), "pos_type": pos_type,
                        "cost": float(pos.avg_cost_price), "current": current_price,
                        "change_pct": round(change_pct, 2), "threshold_pct": sl_pct,
                    })
                    entry = self._svc._resolve_entry_attribution(pos.symbol)
                    entry_name = entry.get("strategy_name") if entry else None
                    entry_type = entry.get("strategy_type") if entry else None
                    sl_details = {
                        "symbol": pos.symbol, "qty": pos.qty, "pos_type": pos_type,
                        "price": current_price, "change_pct": round(change_pct, 2),
                    }
                    sl_closed = self._svc.analytics.plan_closed_lots_for_symbol(
                        symbol=pos.symbol,
                        direction=pos_type,
                        close_qty=float(abs(pos.qty)),
                    )
                    if sl_closed:
                        sl_details["closed_lots"] = sl_closed
                    if entry_name:
                        sl_details["strategy_name"] = entry_name
                        sl_details["entry_strategy_name"] = entry_name
                    if entry_type:
                        sl_details["strategy_type"] = entry_type
                    self._svc.audit.log("STOP_LOSS_TRIGGERED", "position", pos.position_id, sl_details)
                    self._svc.analytics.record(
                        "STOP_LOSS_TRIGGERED",
                        symbol=pos.symbol,
                        strategy_name=entry_name,
                        strategy_type=entry_type,
                        side="SELL" if pos_type == "long" else "BUY",
                        qty=abs(pos.qty),
                        price=current_price,
                        change_pct=round(change_pct, 2),
                        trading_mode=self._svc.trading_mode,
                        idempotency_key=TradeAnalyticsService.exit_idempotency_key(
                            "STOP_LOSS_TRIGGERED", str(pos.position_id),
                        ),
                        details=sl_details,
                    )
                    cooldown_min = int(bot_setting.entry_cooldown_after_stop_loss_min or 0)
                    if cooldown_min > 0:
                        entry_attribution.record_stop_loss(
                            pos.symbol,
                            cooldown_minutes=cooldown_min,
                            blocked_entry_side="BUY" if pos_type == "long" else "SELL",
                        )
                    self._svc.notification.notify(
                        NotificationEvent.STOP_LOSS_TRIGGERED,
                        f"Stop loss [{pos_type}]: {pos.symbol} {abs(pos.qty)}株 @ {current_price} ({round(change_pct, 2)}%)",
                        {"symbol": pos.symbol, "qty": abs(pos.qty), "pos_type": pos_type, "price": current_price},
                    )
            elif tp_pct > 0 and change_pct >= tp_pct:
                # 利確閾値到達
                self._svc._recycle_pending_close_order(pos.symbol, current_price)
                if self._svc._has_pending_close(pos.symbol) or self._svc._has_recent_rejected_close(pos.symbol):
                    continue
                close_order = self._svc._create_close_order(pos, current_price, f"Take Profit (+{round(change_pct, 1)}%)")
                if close_order.status in {"PENDING", "PARTIAL", "FILLED"}:
                    take_profit_hits.append({
                        "symbol": pos.symbol, "qty": abs(pos.qty), "pos_type": pos_type,
                        "cost": float(pos.avg_cost_price), "current": current_price,
                        "change_pct": round(change_pct, 2), "threshold_pct": tp_pct,
                    })
                    entry = self._svc._resolve_entry_attribution(pos.symbol)
                    entry_name = entry.get("strategy_name") if entry else None
                    entry_type = entry.get("strategy_type") if entry else None
                    tp_details = {
                        "symbol": pos.symbol, "qty": pos.qty, "pos_type": pos_type,
                        "price": current_price, "change_pct": round(change_pct, 2),
                    }
                    tp_closed = self._svc.analytics.plan_closed_lots_for_symbol(
                        symbol=pos.symbol,
                        direction=pos_type,
                        close_qty=float(abs(pos.qty)),
                    )
                    if tp_closed:
                        tp_details["closed_lots"] = tp_closed
                    if entry_name:
                        tp_details["strategy_name"] = entry_name
                        tp_details["entry_strategy_name"] = entry_name
                    if entry_type:
                        tp_details["strategy_type"] = entry_type
                    self._svc.audit.log("TAKE_PROFIT_TRIGGERED", "position", pos.position_id, tp_details)
                    self._svc.analytics.record(
                        "TAKE_PROFIT_TRIGGERED",
                        symbol=pos.symbol,
                        strategy_name=entry_name,
                        strategy_type=entry_type,
                        side="SELL" if pos_type == "long" else "BUY",
                        qty=abs(pos.qty),
                        price=current_price,
                        change_pct=round(change_pct, 2),
                        trading_mode=self._svc.trading_mode,
                        idempotency_key=TradeAnalyticsService.exit_idempotency_key(
                            "TAKE_PROFIT_TRIGGERED", str(pos.position_id),
                        ),
                        details=tp_details,
                    )
                    entry_attribution.clear_entry(pos.symbol)
                    self._svc.notification.notify(
                        NotificationEvent.TAKE_PROFIT_TRIGGERED,
                        f"Take profit [{pos_type}]: {pos.symbol} {abs(pos.qty)}株 @ {current_price} (+{round(change_pct, 2)}%)",
                        {"symbol": pos.symbol, "qty": abs(pos.qty), "pos_type": pos_type, "price": current_price},
                    )

        daily_pl = self._svc._compute_daily_realized_pl()
        max_daily_loss = bot_setting.max_daily_loss if bot_setting else Decimal("0")
        emergency = self._svc.bot_setting_repo.get_latest().emergency_stop_active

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
