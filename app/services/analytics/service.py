"""取引分析イベントの記録とチューニング集計。"""

import logging
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Optional, Any, Literal, Union

from sqlalchemy.orm import Session

from app.core.trading_constants import (
    ANALYTICS_PSEUDO_STRATEGIES,
    EXIT_STRATEGY_FALLBACK_LABEL,
    USMarketSession,
)
from app.models.trade_analytics_event import TradeAnalyticsEvent
from app.repositories.trade_analytics_repository import TradeAnalyticsRepository
from app.services.analytics.position_lot_linking import (
    closed_lots_from_exit,
    entry_lot_id,
    match_round_trips_by_lots,
    open_lot_qty,
    plan_closed_lots,
)

logger = logging.getLogger(__name__)

EXIT_EVENT_TYPES = (
    "STOP_LOSS_TRIGGERED",
    "TAKE_PROFIT_TRIGGERED",
    "SESSION_CLOSE_TRIGGERED",
)
EXIT_KIND_LABELS = {
    "STOP_LOSS_TRIGGERED": "損切",
    "TAKE_PROFIT_TRIGGERED": "利確",
    "SESSION_CLOSE_TRIGGERED": "終場決済",
    "STRATEGY_EXIT_TRIGGERED": "戦略決済",
    "ORDER_FILLED": "戦略決済",
}
UNMATCHED_ENTRY_EXPLANATION = (
    "建玉注文IDに対応する決済イベントが記録されていません。"
    "二重エントリーやログ欠落が疑われます。"
)
_TRIP_EXIT_FIELD: dict[str, str] = {
    "STOP_LOSS_TRIGGERED": "stop_loss",
    "TAKE_PROFIT_TRIGGERED": "take_profit",
    "SESSION_CLOSE_TRIGGERED": "session_close",
    "ORDER_FILLED": "strategy_exit",
    "STRATEGY_EXIT_TRIGGERED": "strategy_exit",
}
ORDER_EVENT_TYPES = ("ORDER_CREATED", "ORDER_FILLED", "ORDER_REJECTED")
SIGNAL_EVENT_TYPES = ("SIGNAL_BUY", "SIGNAL_SELL", "SIGNAL_FILTERED")

PeriodKey = Literal["today", "7d", "30d"]

PERIOD_LABELS: dict[PeriodKey, str] = {
    "today": "今日（米国取引日）",
    "7d": "過去7日",
    "30d": "過去30日",
}


def resolve_period_since(period: Optional[PeriodKey] = None, *, days: Optional[int] = None) -> tuple[datetime, PeriodKey, str]:
    """集計期間の開始時刻・キー・表示ラベルを返す。"""
    if period == "today":
        return USMarketSession.market_day_start(), "today", PERIOD_LABELS["today"]
    if period == "7d":
        return datetime.now(timezone.utc) - timedelta(days=7), "7d", PERIOD_LABELS["7d"]
    if period == "30d":
        return datetime.now(timezone.utc) - timedelta(days=30), "30d", PERIOD_LABELS["30d"]
    d = max(days or 30, 1)
    key: PeriodKey = "7d" if d <= 7 else "30d"
    return datetime.now(timezone.utc) - timedelta(days=d), key, f"過去{d}日"


class TradeAnalyticsService:
    """戦略チューニング用データの記録・集計。記録失敗は取引処理を止めない。"""

    def __init__(self, db: Session) -> None:
        self.db = db
        self.repo = TradeAnalyticsRepository(db)

    def record(
        self,
        event_type: str,
        *,
        symbol: Optional[str] = None,
        strategy_name: Optional[str] = None,
        strategy_type: Optional[str] = None,
        signal: Optional[str] = None,
        side: Optional[str] = None,
        qty: Union[float, Decimal, None] = None,
        price: Union[float, Decimal, None] = None,
        change_pct: Union[float, Decimal, None] = None,
        score: Union[float, Decimal, None] = None,
        trading_mode: Optional[str] = None,
        broker_order_id: Optional[str] = None,
        idempotency_key: Optional[str] = None,
        message: Optional[str] = None,
        details: Optional[dict[str, Any]] = None,
        created_at: Optional[datetime] = None,
    ) -> Optional[TradeAnalyticsEvent]:
        """分析イベントを1件記録する。idempotency_key 重複時はスキップ。失敗時は None。"""
        try:
            if idempotency_key and self.repo.exists_by_idempotency_key(idempotency_key):
                return None
            entry = TradeAnalyticsEvent(
                event_type=event_type,
                symbol=symbol,
                strategy_name=strategy_name,
                strategy_type=strategy_type,
                signal=signal,
                side=side,
                qty=Decimal(str(qty)) if qty is not None else None,
                price=Decimal(str(price)) if price is not None else None,
                change_pct=Decimal(str(change_pct)) if change_pct is not None else None,
                score=Decimal(str(score)) if score is not None else None,
                trading_mode=trading_mode,
                broker_order_id=broker_order_id,
                idempotency_key=idempotency_key,
                message=message,
                details=details,
            )
            if created_at is not None:
                entry.created_at = created_at
            self.repo.create(entry)
            return entry
        except Exception:
            logger.exception("Failed to record trade analytics event: %s %s", event_type, symbol)
            return None

    @staticmethod
    def signal_idempotency_key(
        signal: str,
        symbol: str,
        strategy_name: str,
        minute_key: str,
    ) -> str:
        """同一分・同一銘柄・同一戦略のシグナル重複を防ぐキー。"""
        return f"SIGNAL:{signal}:{symbol}:{strategy_name}:{minute_key}"

    @staticmethod
    def order_idempotency_key(event_type: str, broker_order_id: str) -> str:
        """注文イベントの重複を防ぐキー。"""
        return f"{event_type}:{broker_order_id}"

    @staticmethod
    def exit_idempotency_key(event_type: str, position_id: str) -> str:
        """損切・利確の重複記録を防ぐキー。"""
        return f"{event_type}:{position_id}"

    @staticmethod
    def session_close_idempotency_key(broker_order_id: str) -> str:
        """終場決済の重複記録を防ぐキー。"""
        return f"SESSION_CLOSE_TRIGGERED:{broker_order_id}"

    def record_broker_order(
        self,
        *,
        symbol: str,
        side: str,
        qty: Union[float, Decimal],
        broker_order_id: str,
        status: str,
        trading_mode: Optional[str],
        strategy_name: Optional[str] = None,
        strategy_type: Optional[str] = None,
        price: Union[float, Decimal, None] = None,
        close_reason: Optional[str] = None,
        created_at: Optional[datetime] = None,
    ) -> None:
        """ブローカー直発注（リスク決済・終場決済等）の注文イベントを記録する。"""
        details: dict[str, Any] = {
            "broker_order_id": broker_order_id,
            "status": status,
        }
        if close_reason:
            details["close_reason"] = close_reason
        self.record(
            "ORDER_CREATED",
            symbol=symbol,
            strategy_name=strategy_name,
            strategy_type=strategy_type,
            side=side,
            qty=qty,
            price=price,
            trading_mode=trading_mode,
            broker_order_id=broker_order_id,
            idempotency_key=self.order_idempotency_key("ORDER_CREATED", broker_order_id),
            details=details,
            created_at=created_at,
        )
        if status in ("FILLED", "PARTIAL"):
            fill_at = created_at
            if fill_at is not None:
                if fill_at.tzinfo is None:
                    fill_at = fill_at.replace(tzinfo=timezone.utc)
                fill_at = fill_at + timedelta(milliseconds=1)
            self.record(
                "ORDER_FILLED",
                symbol=symbol,
                strategy_name=strategy_name,
                strategy_type=strategy_type,
                side=side,
                qty=qty,
                price=price,
                trading_mode=trading_mode,
                broker_order_id=broker_order_id,
                idempotency_key=self.order_idempotency_key("ORDER_FILLED", broker_order_id),
                details=details,
                created_at=fill_at,
            )

    def record_session_close(
        self,
        *,
        symbol: str,
        side: str,
        qty: Union[float, Decimal],
        broker_order_id: str,
        status: str,
        trading_mode: Optional[str],
        reason: str,
        strategy_name: Optional[str] = None,
        strategy_type: Optional[str] = None,
        price: Union[float, Decimal, None] = None,
        created_at: Optional[datetime] = None,
    ) -> None:
        """終場前の自動決済を分析イベントとして記録する（エントリー戦略に帰属）。"""
        base_at = created_at or datetime.now(timezone.utc)
        if base_at.tzinfo is None:
            base_at = base_at.replace(tzinfo=timezone.utc)
        close_direction = "long" if (side or "").upper() == "SELL" else "short"
        closed_lots = self.plan_closed_lots_for_symbol(
            symbol=symbol,
            direction=close_direction,
            close_qty=float(qty),
            before=base_at,
        )
        details: dict[str, Any] = {
            "reason": reason,
            "broker_order_id": broker_order_id,
            "exit_channel": "session_close",
        }
        if closed_lots:
            details["closed_lots"] = closed_lots
        if strategy_name:
            details["entry_strategy_name"] = strategy_name
        self.record(
            "SESSION_CLOSE_TRIGGERED",
            symbol=symbol,
            strategy_name=strategy_name,
            strategy_type=strategy_type,
            side=side,
            qty=qty,
            price=price,
            trading_mode=trading_mode,
            broker_order_id=broker_order_id,
            message=reason,
            idempotency_key=self.session_close_idempotency_key(broker_order_id),
            details=details,
            created_at=base_at,
        )
        self.record_broker_order(
            symbol=symbol,
            side=side,
            qty=qty,
            broker_order_id=broker_order_id,
            status=status,
            trading_mode=trading_mode,
            strategy_name=strategy_name,
            strategy_type=strategy_type,
            price=price,
            close_reason=reason,
            created_at=base_at + timedelta(milliseconds=1),
        )

    def plan_closed_lots_for_symbol(
        self,
        *,
        symbol: str,
        direction: str,
        close_qty: float,
        before: Optional[datetime] = None,
        lookback_days: int = 7,
    ) -> list[dict[str, Any]]:
        """決済記録前に、閉じる建玉ロット（entry broker_order_id）を計算する。"""
        if close_qty <= 0 or not symbol:
            return []
        since = datetime.now(timezone.utc) - timedelta(days=max(lookback_days, 1))
        if direction == "long":
            entries = [
                e for e in self.repo.list_long_entry_fills_chronological(since=since, limit=500)
                if e.symbol == symbol
            ]
        else:
            entries = [
                e for e in self.repo.list_short_entry_fills_chronological(since=since, limit=500)
                if e.symbol == symbol
            ]
        exits = [
            e for e in self.repo.list_exit_events_chronological(since=since, limit=500)
            if e.symbol == symbol and self.close_direction(e) == direction
        ]
        if before is not None:
            before_utc = before if before.tzinfo else before.replace(tzinfo=timezone.utc)
            entries = [e for e in entries if e.created_at and e.created_at <= before_utc]
            exits = [e for e in exits if e.created_at and e.created_at < before_utc]
        return plan_closed_lots(entries, exits, close_qty=close_qty)

    def get_open_lot_qty(self, symbol: str, direction: str, *, lookback_days: int = 7) -> float:
        """DB 上の未決済ロット株数（ブローカー反映遅延より信頼）。"""
        since = datetime.now(timezone.utc) - timedelta(days=max(lookback_days, 1))
        if direction == "long":
            entries = [
                e for e in self.repo.list_long_entry_fills_chronological(since=since, limit=500)
                if e.symbol == symbol
            ]
        else:
            entries = [
                e for e in self.repo.list_short_entry_fills_chronological(since=since, limit=500)
                if e.symbol == symbol
            ]
        exits = [
            e for e in self.repo.list_exit_events_chronological(since=since, limit=500)
            if e.symbol == symbol and self.close_direction(e) == direction
        ]
        return open_lot_qty(entries, exits)

    def repair_exit_lot_links(self, *, since: Optional[datetime] = None) -> int:
        """closed_lots 未設定の決済イベントへ、ロット紐付けを遡及付与する。"""
        since = since or (datetime.now(timezone.utc) - timedelta(days=30))
        long_entries = self.repo.list_long_entry_fills_chronological(since=since, limit=500)
        short_entries = self.repo.list_short_entry_fills_chronological(since=since, limit=500)
        exits = self.repo.list_exit_events_chronological(since=since, limit=500)
        repaired = 0
        for ex in exits:
            if closed_lots_from_exit(ex):
                continue
            direction = self.close_direction(ex)
            if not direction or not ex.symbol:
                continue
            entries = [
                e for e in (long_entries if direction == "long" else short_entries)
                if e.symbol == ex.symbol and e.created_at and ex.created_at and e.created_at <= ex.created_at
            ]
            prior_exits = [
                e for e in exits
                if e.symbol == ex.symbol
                and self.close_direction(e) == direction
                and e.created_at
                and ex.created_at
                and e.created_at < ex.created_at
            ]
            planned = plan_closed_lots(entries, prior_exits, close_qty=float(ex.qty or 0))
            if not planned:
                continue
            details = dict(ex.details or {})
            details["closed_lots"] = planned
            ex.details = details
            repaired += 1
        if repaired:
            self.db.commit()
        return repaired

    def repair_misclassified_cover_fills(self, *, since: Optional[datetime] = None) -> int:
        """買戻しがロング建玉として誤記録されたケースを修復する（ブローカー遅延起因）。"""
        since = since or (datetime.now(timezone.utc) - timedelta(days=7))
        self.repair_exit_lot_links(since=since)
        short_entries = self.repo.list_short_entry_fills_chronological(since=since, limit=500)
        exit_events = self.repo.list_exit_events_chronological(since=since, limit=500)
        short_exits = [e for e in exit_events if self.close_direction(e) == "short"]
        _, unmatched = match_round_trips_by_lots(short_entries, short_exits, direction="short")
        if not unmatched:
            return 0

        entry_by_lot = {entry_lot_id(e): e for e in short_entries}
        repaired = 0
        for row in unmatched:
            lot_id = str(row.get("entry_broker_order_id") or "")
            short_ent = entry_by_lot.get(lot_id)
            if short_ent is None or not short_ent.symbol or not short_ent.created_at:
                continue
            buy_fills = (
                self.db.query(TradeAnalyticsEvent)
                .filter(
                    TradeAnalyticsEvent.event_type == "ORDER_FILLED",
                    TradeAnalyticsEvent.side == "BUY",
                    TradeAnalyticsEvent.symbol == short_ent.symbol,
                    TradeAnalyticsEvent.created_at > short_ent.created_at,
                )
                .order_by(TradeAnalyticsEvent.created_at.asc())
                .limit(20)
                .all()
            )
            for buy in buy_fills:
                details = dict(buy.details or {})
                if details.get("position_intent") == "cover_short" or details.get("is_entry") is False:
                    continue
                exit_key = self.order_idempotency_key("STRATEGY_EXIT_TRIGGERED", buy.broker_order_id or "")
                if self.repo.exists_by_idempotency_key(exit_key):
                    continue
                cover_qty = min(float(row.get("qty") or 0), float(buy.qty or 0))
                if cover_qty <= 0:
                    continue
                closed_lots = [{
                    "entry_broker_order_id": lot_id,
                    "qty": cover_qty,
                    "entry_strategy": short_ent.strategy_name,
                    "entry_at": short_ent.created_at.isoformat() if short_ent.created_at else None,
                }]
                entry_name = short_ent.strategy_name
                self.record(
                    "STRATEGY_EXIT_TRIGGERED",
                    symbol=short_ent.symbol,
                    strategy_name=entry_name,
                    strategy_type=short_ent.strategy_type,
                    side="BUY",
                    qty=cover_qty,
                    price=buy.price,
                    trading_mode=buy.trading_mode,
                    broker_order_id=buy.broker_order_id,
                    message="Repaired: strategy BUY (cover short)",
                    idempotency_key=exit_key,
                    details={
                        "entry_strategy_name": entry_name,
                        "exit_channel": "strategy_signal",
                        "position_side": "short",
                        "position_intent": "cover_short",
                        "closed_lots": closed_lots,
                        "repaired": True,
                    },
                    created_at=buy.created_at,
                )
                details["is_entry"] = False
                details["position_intent"] = "cover_short"
                buy.details = details
                repaired += 1
                break
        if repaired:
            self.db.commit()
        return repaired

    def repair_session_close_orphans(self, *, since: Optional[datetime] = None) -> int:
        """終場決済で紐付け漏れしたロング建玉を closed_lots に追記する。"""
        since = since or (datetime.now(timezone.utc) - timedelta(days=7))
        self.repair_exit_lot_links(since=since)
        long_entries = self.repo.list_long_entry_fills_chronological(since=since, limit=500)
        exit_events = self.repo.list_exit_events_chronological(since=since, limit=500)
        long_exits = [e for e in exit_events if self.close_direction(e) == "long"]
        _, unmatched = match_round_trips_by_lots(long_entries, long_exits, direction="long")
        if not unmatched:
            return 0

        session_closes = [
            e for e in exit_events
            if e.event_type == "SESSION_CLOSE_TRIGGERED" and e.symbol
        ]
        entry_by_lot = {entry_lot_id(e): e for e in long_entries}
        repaired = 0
        for row in unmatched:
            lot_id = str(row.get("entry_broker_order_id") or "")
            ent = entry_by_lot.get(lot_id)
            if ent is None or not ent.symbol or not ent.created_at:
                continue
            for sc in sorted(session_closes, key=lambda e: e.created_at or datetime.min.replace(tzinfo=timezone.utc)):
                if sc.symbol != ent.symbol or not sc.created_at or sc.created_at < ent.created_at:
                    continue
                details = dict(sc.details or {})
                lots = list(details.get("closed_lots") or [])
                if any(str(x.get("entry_broker_order_id")) == lot_id for x in lots):
                    break
                lots.append({
                    "entry_broker_order_id": lot_id,
                    "qty": float(row.get("qty") or ent.qty or 0),
                    "entry_strategy": ent.strategy_name,
                    "entry_at": ent.created_at.isoformat() if ent.created_at else None,
                })
                details["closed_lots"] = lots
                sc.details = details
                repaired += 1
                break
        if repaired:
            self.db.commit()
        return repaired

    def collect_unmatched_entry_lots(
        self,
        *,
        since: Optional[datetime] = None,
        limit: int = 5000,
    ) -> list[dict[str, Any]]:
        """未決済ロット（決済イベントと突合できなかった建玉）を列挙する（読み取り専用）。"""
        since = since or datetime(2020, 1, 1, tzinfo=timezone.utc)
        long_entries = self.repo.list_long_entry_fills_chronological(since=since, limit=limit)
        short_entries = self.repo.list_short_entry_fills_chronological(since=since, limit=limit)
        exit_events = self.repo.list_exit_events_chronological(since=since, limit=limit)
        long_block = self._direction_summary_block("long", long_entries, exit_events)
        short_block = self._direction_summary_block("short", short_entries, exit_events)
        rows = long_block["unmatched_entries"] + short_block["unmatched_entries"]
        for row in rows:
            lot_id = row.get("entry_broker_order_id")
            if not lot_id:
                continue
            row["explanation"] = UNMATCHED_ENTRY_EXPLANATION
        return rows

    def prune_orphan_entry_logs(
        self,
        *,
        since: Optional[datetime] = None,
        dry_run: bool = False,
    ) -> dict[str, Any]:
        """幽霊建玉ログ（未突合エントリー注文）を削除する。取引・Pnl には影響しない。"""
        unmatched = self.collect_unmatched_entry_lots(since=since)
        lot_ids = sorted({
            str(row["entry_broker_order_id"])
            for row in unmatched
            if row.get("entry_broker_order_id")
        })
        preview = [
            {
                "entry_broker_order_id": row.get("entry_broker_order_id"),
                "symbol": row.get("symbol"),
                "direction": row.get("direction"),
                "qty": row.get("qty"),
                "entry_at": row.get("entry_at"),
            }
            for row in unmatched
        ]
        if dry_run:
            return {
                "dry_run": True,
                "orphan_lot_count": len(lot_ids),
                "orphan_lot_ids": lot_ids,
                "orphans": preview,
            }
        removed = self.repo.delete_entry_order_events_by_broker_order_ids(lot_ids)
        return {
            "dry_run": False,
            "orphan_lot_count": len(lot_ids),
            "orphan_lot_ids": lot_ids,
            "events_removed": removed,
            "orphans": preview,
        }

    def repair_exit_strategy_attribution(self, *, since: Optional[datetime] = None) -> int:
        """戦略名欠落の決済イベントに、直前のエントリー戦略を書き戻す。"""
        since = since or (datetime.now(timezone.utc) - timedelta(days=30))
        repaired = 0
        for ev in self.repo.list_exit_events_chronological(since=since, limit=500):
            if ev.strategy_name:
                continue
            looked = (
                self.lookup_entry_strategy(ev.symbol or "", before=ev.created_at)
                if ev.symbol
                else None
            )
            name = self.resolve_exit_strategy_name(ev, fallback_lookup=looked)
            if not name:
                continue
            ev.strategy_name = name
            details = dict(ev.details or {})
            details["entry_strategy_name"] = name
            if looked and looked.get("strategy_type"):
                details["strategy_type"] = looked["strategy_type"]
                ev.strategy_type = looked["strategy_type"]
            ev.details = details
            repaired += 1
        if repaired:
            self.db.commit()
        return repaired

    @staticmethod
    def _merge_exit_events(
        risk_exits: list[TradeAnalyticsEvent],
        strategy_sell_fills: list[TradeAnalyticsEvent],
        strategy_buy_fills: list[TradeAnalyticsEvent],
    ) -> list[TradeAnalyticsEvent]:
        """リスク決済と戦略決済注文を統合する。"""
        merged = list(risk_exits)
        risk_order_ids = {
            (ev.details or {}).get("broker_order_id")
            for ev in risk_exits
            if ev.details
        }
        risk_order_ids |= {ev.broker_order_id for ev in risk_exits if ev.broker_order_id}
        for fill in (*strategy_sell_fills, *strategy_buy_fills):
            if fill.broker_order_id and fill.broker_order_id in risk_order_ids:
                continue
            merged.append(fill)
        merged.sort(key=lambda e: e.created_at)
        return merged

    @staticmethod
    def _aggregate_trip_exits(
        matched_trips: list[dict[str, Any]],
        unmatched_entries: list[dict[str, Any]],
    ) -> tuple[dict[str, dict[str, int]], dict[str, dict[str, int]]]:
        """突合結果から銘柄別・戦略別の決済内訳を作る。"""
        from collections import defaultdict

        def _empty() -> dict[str, int]:
            return {
                "stop_loss": 0,
                "take_profit": 0,
                "session_close": 0,
                "strategy_exit": 0,
                "matched": 0,
                "open": 0,
            }

        by_symbol: dict[str, dict[str, int]] = defaultdict(_empty)
        by_strategy: dict[str, dict[str, int]] = defaultdict(_empty)
        for trip in matched_trips:
            sym = trip.get("symbol") or ""
            field = _TRIP_EXIT_FIELD.get(trip.get("exit_event_type") or "", "strategy_exit")
            by_symbol[sym][field] += 1
            by_symbol[sym]["matched"] += 1
            strat = trip.get("entry_strategy")
            if strat and strat not in ANALYTICS_PSEUDO_STRATEGIES:
                by_strategy[strat][field] += 1
        for row in unmatched_entries:
            sym = row.get("symbol") or ""
            by_symbol[sym]["open"] += 1
        return dict(by_symbol), dict(by_strategy)

    @staticmethod
    def _ledger_sort_instant(ev: TradeAnalyticsEvent) -> datetime:
        """台帳表示用。約定は注文よりわずかに後として並べる。"""
        at = ev.created_at
        if at.tzinfo is None:
            at = at.replace(tzinfo=timezone.utc)
        if ev.event_type == "ORDER_FILLED":
            return at + timedelta(milliseconds=1)
        return at

    @staticmethod
    def close_direction(ev: TradeAnalyticsEvent) -> Optional[str]:
        """決済がロング側かショート側か。SELL決済=ロング、BUY決済=ショート。"""
        side = (ev.side or "").upper()
        if ev.event_type == "ORDER_FILLED":
            if not (ev.details or {}).get("close_reason"):
                return None
            return "long" if side == "SELL" else "short"
        if side == "SELL":
            return "long"
        if side == "BUY":
            return "short"
        details = ev.details or {}
        pos_type = str(details.get("pos_type") or "").lower()
        if pos_type == "short":
            return "short"
        if pos_type == "long":
            return "long"
        if ev.event_type in (
            "STOP_LOSS_TRIGGERED",
            "TAKE_PROFIT_TRIGGERED",
            "SESSION_CLOSE_TRIGGERED",
            "STRATEGY_EXIT_TRIGGERED",
        ):
            return "long"
        return None

    @staticmethod
    def entry_direction(ent: TradeAnalyticsEvent) -> str:
        """建玉方向。BUY=ロング、SELL=ショート。"""
        return "long" if (ent.side or "").upper() == "BUY" else "short"

    @staticmethod
    def _filter_exits_for_direction(
        exit_events: list[TradeAnalyticsEvent],
        direction: str,
    ) -> list[TradeAnalyticsEvent]:
        return [
            ev for ev in exit_events
            if TradeAnalyticsService.close_direction(ev) == direction
        ]

    @staticmethod
    def _exit_kind_for_event(ev: TradeAnalyticsEvent) -> str:
        if ev.event_type == "ORDER_FILLED":
            return EXIT_KIND_LABELS["STRATEGY_EXIT_TRIGGERED"]
        return EXIT_KIND_LABELS.get(ev.event_type, ev.event_type)

    @staticmethod
    def _direction_summary_block(
        direction: str,
        entry_fills: list[TradeAnalyticsEvent],
        exit_events: list[TradeAnalyticsEvent],
    ) -> dict[str, Any]:
        """ロング/ショート片側の集計。"""
        filtered_exits = TradeAnalyticsService._filter_exits_for_direction(exit_events, direction)
        matched, unmatched = TradeAnalyticsService.match_round_trips(
            entry_fills, filtered_exits, direction=direction,
        )
        for row in unmatched:
            row["explanation"] = UNMATCHED_ENTRY_EXPLANATION
        sl = sum(1 for e in filtered_exits if e.event_type == "STOP_LOSS_TRIGGERED")
        tp = sum(1 for e in filtered_exits if e.event_type == "TAKE_PROFIT_TRIGGERED")
        session = sum(1 for e in filtered_exits if e.event_type == "SESSION_CLOSE_TRIGGERED")
        risk = sl + tp
        label = "ロング" if direction == "long" else "ショート"
        return {
            "direction": direction,
            "label": label,
            "entries": len(entry_fills),
            "matched_round_trips": len(matched),
            "open_round_trips": len(unmatched),
            "stop_loss": sl,
            "take_profit": tp,
            "session_close": session,
            "total_exits": len(filtered_exits),
            "risk_exits": risk,
            "win_rate_pct": round(100.0 * tp / risk, 1) if risk else None,
            "matched_trips": matched,
            "unmatched_entries": unmatched,
        }

    @staticmethod
    def _event_at_utc(ev: TradeAnalyticsEvent) -> datetime:
        at = ev.created_at
        if at.tzinfo is None:
            return at.replace(tzinfo=timezone.utc)
        return at

    @staticmethod
    def match_round_trips(
        entry_fills: list[TradeAnalyticsEvent],
        exit_events: list[TradeAnalyticsEvent],
        *,
        direction: str = "long",
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        """建玉ロットID（broker_order_id）で決済と突合する。"""
        matched, unmatched = match_round_trips_by_lots(
            entry_fills, exit_events, direction=direction,
        )
        for row in matched:
            et = row.get("exit_event_type", "")
            row["exit_kind"] = EXIT_KIND_LABELS.get(et, et)
        return matched, unmatched

    def repair_missing_entry_fills(self, *, since: Optional[datetime] = None) -> int:
        """ORDER_CREATED 済み・ORDER_FILLED 未記録のエントリー注文に約定イベントを補完する。"""
        created_rows = self.repo.list_events(
            event_type="ORDER_CREATED",
            since=since,
            limit=500,
        )
        repaired = 0
        for row in created_rows:
            if row.details and row.details.get("close_reason"):
                continue
            if not row.broker_order_id:
                continue
            fill_key = self.order_idempotency_key("ORDER_FILLED", row.broker_order_id)
            if self.repo.exists_by_idempotency_key(fill_key):
                continue
            fill_at = row.created_at
            if fill_at.tzinfo is None:
                fill_at = fill_at.replace(tzinfo=timezone.utc)
            self.record(
                "ORDER_FILLED",
                symbol=row.symbol,
                strategy_name=row.strategy_name,
                strategy_type=row.strategy_type,
                side=row.side,
                qty=row.qty,
                price=row.price,
                trading_mode=row.trading_mode,
                broker_order_id=row.broker_order_id,
                idempotency_key=fill_key,
                details=row.details,
                created_at=fill_at + timedelta(milliseconds=1),
            )
            repaired += 1
        return repaired

    def get_events(
        self,
        *,
        event_type: Optional[str] = None,
        symbol: Optional[str] = None,
        strategy_name: Optional[str] = None,
        period: Optional[PeriodKey] = None,
        days: int = 7,
        limit: int = 200,
    ) -> list[TradeAnalyticsEvent]:
        """指定期間のイベント一覧を返す。"""
        since, _, _ = resolve_period_since(period, days=days)
        return self.repo.list_events(
            event_type=event_type,
            symbol=symbol,
            strategy_name=strategy_name,
            since=since,
            limit=limit,
        )

    def lookup_entry_strategy(
        self,
        symbol: str,
        *,
        lookback_days: int = 7,
        before: Optional[datetime] = None,
    ) -> Optional[dict[str, Optional[str]]]:
        """損切・利確時にエントリー戦略を復元する（再起動後フォールバック）。"""
        since = datetime.now(timezone.utc) - timedelta(days=max(lookback_days, 1))
        if before is not None:
            before_utc = before if before.tzinfo else before.replace(tzinfo=timezone.utc)
            since = min(since, before_utc - timedelta(days=lookback_days))
        name, stype = self.repo.latest_entry_strategy_for_symbol(
            symbol, since=since, before=before,
        )
        if not name:
            return None
        return {"strategy_name": name, "strategy_type": stype}

    @staticmethod
    def resolve_exit_strategy_name(
        event: TradeAnalyticsEvent,
        *,
        fallback_lookup: Optional[dict[str, Optional[str]]] = None,
    ) -> Optional[str]:
        """決済イベントのエントリー戦略名を解決する。"""
        if event.strategy_name:
            return event.strategy_name
        details = event.details or {}
        for key in ("entry_strategy_name", "strategy_name"):
            name = details.get(key)
            if name:
                return str(name)
        if fallback_lookup:
            return fallback_lookup.get("strategy_name")
        return None

    def run_lot_link_maintenance(
        self,
        *,
        since: Optional[datetime] = None,
        include_legacy_repairs: bool = True,
    ) -> dict[str, int]:
        """分析DBのロット紐付け修復を一括実行する（メンテナンス専用。GET API からは呼ばない）。"""
        since = since or (datetime.now(timezone.utc) - timedelta(days=30))
        counts = {
            "missing_entry_fills": self.repair_missing_entry_fills(since=since),
            "exit_lot_links": self.repair_exit_lot_links(since=since),
            "exit_strategy": self.repair_exit_strategy_attribution(since=since),
        }
        if include_legacy_repairs:
            counts["misclassified_covers"] = self.repair_misclassified_cover_fills(since=since)
            counts["session_close_orphans"] = self.repair_session_close_orphans(since=since)
        return counts

    def build_tuning_summary(
        self,
        *,
        period: Optional[PeriodKey] = None,
        days: int = 30,
    ) -> dict[str, Any]:
        """銘柄・戦略別の集計と調整提案を返す（読み取り専用）。"""
        since, period_key, period_label = resolve_period_since(period, days=days)
        long_entries = self.repo.list_long_entry_fills_chronological(since=since, limit=500)
        short_entries = self.repo.list_short_entry_fills_chronological(since=since, limit=500)
        # STRATEGY_EXIT_TRIGGERED を含む。ORDER_FILLED の SELL/BUY はショート建玉と混同するため使わない。
        exit_events = self.repo.list_exit_events_chronological(since=since, limit=500)

        long_block = self._direction_summary_block("long", long_entries, exit_events)
        short_block = self._direction_summary_block("short", short_entries, exit_events)
        matched_trips = long_block["matched_trips"] + short_block["matched_trips"]
        unmatched_entries = long_block["unmatched_entries"] + short_block["unmatched_entries"]
        sym_trip_exits, strat_trip_exits = self._aggregate_trip_exits(
            matched_trips, unmatched_entries,
        )

        track_types = list(EXIT_EVENT_TYPES + ORDER_EVENT_TYPES + SIGNAL_EVENT_TYPES)

        by_symbol: dict[str, dict[str, int]] = {}
        for sym, etype, cnt in self.repo.count_by_symbol_and_type(track_types, since=since):
            key = sym or "（銘柄不明）"
            by_symbol.setdefault(key, {})[etype] = cnt

        entry_by_symbol = dict(self.repo.count_entry_orders(since=since, group_by="symbol"))
        entry_by_strategy = dict(self.repo.count_entry_orders(since=since, group_by="strategy"))
        fill_by_symbol = dict(self.repo.count_entry_fills(since=since, group_by="symbol"))
        short_fill_by_symbol = dict(self.repo.count_short_entry_fills(since=since, group_by="symbol"))
        fill_by_strategy = dict(self.repo.count_entry_fills(since=since, group_by="strategy"))
        short_fill_by_strategy = dict(self.repo.count_short_entry_fills(since=since, group_by="strategy"))

        by_strategy: dict[str, dict[str, int]] = {}
        for strat, etype, cnt in self.repo.count_by_strategy_and_type(track_types, since=since):
            key = strat or EXIT_STRATEGY_FALLBACK_LABEL
            if key in ANALYTICS_PSEUDO_STRATEGIES:
                continue
            if etype == "SESSION_CLOSE_TRIGGERED":
                continue
            by_strategy.setdefault(key, {})[etype] = cnt

        # 戦略名欠落の決済をエントリー戦略へ再帰属（集計の信頼性）
        for ev in self.repo.list_events(
            event_type=None,
            since=since,
            limit=500,
        ):
            if ev.event_type not in (
                "STOP_LOSS_TRIGGERED", "TAKE_PROFIT_TRIGGERED", "STRATEGY_EXIT_TRIGGERED",
            ):
                continue
            if ev.strategy_name:
                continue
            looked = self.lookup_entry_strategy(
                ev.symbol or "",
                before=ev.created_at,
            ) if ev.symbol else None
            strat = self.resolve_exit_strategy_name(ev, fallback_lookup=looked)
            if not strat or strat in ANALYTICS_PSEUDO_STRATEGIES:
                continue
            bucket = by_strategy.setdefault(strat, {})
            bucket[ev.event_type] = bucket.get(ev.event_type, 0) + 1
            fallback = EXIT_STRATEGY_FALLBACK_LABEL
            if fallback in by_strategy and by_strategy[fallback].get(ev.event_type, 0) > 0:
                by_strategy[fallback][ev.event_type] -= 1

        def _score_row(
            key: str,
            counts: dict[str, int],
            *,
            kind: str,
            entries: int,
            entries_filled: int,
            trip_exits: Optional[dict[str, int]] = None,
        ) -> dict[str, Any]:
            te = trip_exits or {}
            sl = te.get("stop_loss", counts.get("STOP_LOSS_TRIGGERED", 0))
            tp = te.get("take_profit", counts.get("TAKE_PROFIT_TRIGGERED", 0))
            session_close = te.get("session_close", counts.get("SESSION_CLOSE_TRIGGERED", 0))
            strategy_exit = te.get("strategy_exit", 0)
            risk_exits = sl + tp
            total_exits = sl + tp + session_close + strategy_exit
            tp_rate = round(100.0 * tp / risk_exits, 1) if risk_exits else None
            long_ent = entries
            if kind == "symbol":
                short_ent = short_fill_by_symbol.get(key, 0)
            else:
                short_ent = short_fill_by_strategy.get(key, 0)
            row: dict[str, Any] = {
                "stop_loss": sl,
                "take_profit": tp,
                "session_close": session_close,
                "strategy_exit": strategy_exit,
                "total_exits": total_exits,
                "matched_round_trips": te.get("matched", 0),
                "open_round_trips": te.get("open", 0),
                "tp_rate_pct": tp_rate,
                "signals": counts.get("SIGNAL_BUY", 0) + counts.get("SIGNAL_SELL", 0),
                "entries": long_ent + short_ent,
                "entries_filled": entries_filled + short_ent,
                "long_entries": long_ent,
                "short_entries": short_ent,
                "orders": long_ent + short_ent,
                "orders_filled": entries_filled + short_ent,
            }
            if kind == "symbol":
                row["symbol"] = key
                row["recommendation"] = _symbol_recommendation(sl, tp, tp_rate)
            else:
                row["strategy_name"] = key
                row["recommendation"] = _strategy_recommendation(sl, tp, tp_rate)
            return row

        symbol_keys = set(by_symbol.keys()) | set(sym_trip_exits.keys())
        symbol_scores = [
            _score_row(
                symbol, by_symbol.get(symbol, {}), kind="symbol",
                entries=entry_by_symbol.get(symbol, 0),
                entries_filled=fill_by_symbol.get(symbol, 0),
                trip_exits=sym_trip_exits.get(symbol),
            )
            for symbol in sorted(symbol_keys)
        ]
        strategy_keys = (
            set(by_strategy.keys())
            | set(entry_by_strategy.keys())
            | set(strat_trip_exits.keys())
        )
        strategy_scores = [
            _score_row(
                strategy, by_strategy.get(strategy, {}), kind="strategy",
                entries=entry_by_strategy.get(strategy, 0),
                entries_filled=fill_by_strategy.get(strategy, 0),
                trip_exits=strat_trip_exits.get(strategy),
            )
            for strategy in sorted(strategy_keys)
        ]

        active_symbols = [
            r for r in symbol_scores
            if r["entries"] > 0 or r["total_exits"] > 0
        ]
        active_strategies = [
            r for r in strategy_scores
            if r["entries"] > 0 or r["total_exits"] > 0
        ]

        # 終場決済とエントリーの突合（表示用戦略名）
        session_entry_strategy: dict[str, str] = {}
        for trip in matched_trips:
            if trip.get("exit_event_type") == "SESSION_CLOSE_TRIGGERED" and trip.get("entry_strategy"):
                session_entry_strategy[f"{trip['symbol']}:{trip['exit_at']}"] = trip["entry_strategy"]

        session_close_rows = []
        for ev in self.repo.list_session_closes(since=since, limit=50):
            looked = (
                self.lookup_entry_strategy(ev.symbol or "", before=ev.created_at)
                if ev.symbol and not ev.strategy_name
                else None
            )
            trip_key = f"{ev.symbol}:{ev.created_at.isoformat()}"
            entry_strat = (
                session_entry_strategy.get(trip_key)
                or (ev.details or {}).get("entry_strategy_name")
                or ev.strategy_name
                or (looked or {}).get("strategy_name")
            )
            reason = ev.message or "auto_session_close"
            if reason == "auto_session_close":
                reason = "取引セッション終了前の自動決済（Bot設定）"
            session_close_rows.append({
                "symbol": ev.symbol,
                "side": ev.side,
                "qty": float(ev.qty) if ev.qty is not None else None,
                "entry_strategy": entry_strat or "（記録漏れ・台帳から復元できず）",
                "created_at": ev.created_at.isoformat(),
                "message": reason,
            })

        ledger_events = self.repo.list_trade_ledger_events(since=since, limit=80)
        ledger_events.sort(key=self._ledger_sort_instant, reverse=True)
        ledger = [_ledger_item(ev) for ev in ledger_events]

        total_long_entries = long_block["entries"]
        total_short_entries = short_block["entries"]
        stop_loss = long_block["stop_loss"] + short_block["stop_loss"]
        take_profit = long_block["take_profit"] + short_block["take_profit"]
        session_close = long_block["session_close"] + short_block["session_close"]
        risk_exits = stop_loss + take_profit
        win_rate_pct = round(100.0 * take_profit / risk_exits, 1) if risk_exits else None

        totals = {
            "entries": total_long_entries + total_short_entries,
            "entries_filled": total_long_entries + total_short_entries,
            "long_entries": total_long_entries,
            "short_entries": total_short_entries,
            "stop_loss": stop_loss,
            "take_profit": take_profit,
            "session_close": session_close,
            "total_exits": long_block["total_exits"] + short_block["total_exits"],
            "risk_exits": risk_exits,
            "win_rate_pct": win_rate_pct,
            "matched_round_trips": len(matched_trips),
            "open_round_trips": len(unmatched_entries),
            "orders": total_long_entries + total_short_entries,
            "orders_filled": total_long_entries + total_short_entries,
        }
        by_direction = [
            {k: v for k, v in long_block.items() if k not in ("matched_trips", "unmatched_entries")},
            {k: v for k, v in short_block.items() if k not in ("matched_trips", "unmatched_entries")},
        ]

        return {
            "period": period_key,
            "period_label": period_label,
            "days": days if period is None else None,
            "since": since.isoformat(),
            "total_events": sum(sum(c.values()) for c in by_symbol.values()),
            "totals": totals,
            "by_direction": by_direction,
            "ledger": ledger,
            "matched_round_trips": matched_trips,
            "unmatched_entries": unmatched_entries,
            "session_closes": session_close_rows,
            "by_symbol": sorted(
                active_symbols,
                key=lambda x: (x["entries"] + x["total_exits"], x.get("symbol", "")),
                reverse=True,
            ),
            "by_strategy": sorted(
                active_strategies,
                key=lambda x: (x["entries"], x.get("strategy_name", "")),
                reverse=True,
            ),
            "notes": [
                f"表示期間: {period_label}（米国株は ET 4:00 区切りの取引日）。",
                "ロング建玉=BUY / ショート建玉=SELL。決済はロング=SELL・ショート=BUY（損切/利確/終場/戦略）。",
                "利確率 = 利確÷（損切+利確）。終場決済は勝率に含めません。",
            ],
        }


def _ledger_position_and_action(ev: TradeAnalyticsEvent) -> tuple[str, str]:
    """台帳用のポジション方向と建玉/決済ラベル。"""
    side = (ev.side or "").upper()
    et = ev.event_type
    close_reason = (ev.details or {}).get("close_reason")

    if et == "STOP_LOSS_TRIGGERED":
        return ("ロング", "損切") if side == "SELL" else ("ショート", "損切")
    if et == "TAKE_PROFIT_TRIGGERED":
        return ("ロング", "利確") if side == "SELL" else ("ショート", "利確")
    if et == "SESSION_CLOSE_TRIGGERED":
        return ("ロング", "終場") if side == "SELL" else ("ショート", "終場")
    if et == "STRATEGY_EXIT_TRIGGERED":
        return ("ロング", "戦略決") if side == "SELL" else ("ショート", "戦略決")
    if et in ("ORDER_CREATED", "ORDER_FILLED"):
        if close_reason:
            pos = "ロング" if side == "SELL" else "ショート"
            reason_l = str(close_reason).lower()
            if (
                "session" in reason_l
                or "終場" in str(close_reason)
                or "終了前" in str(close_reason)
                or "セッション終了" in str(close_reason)
                or reason_l in {"auto_session_close", "session_close"}
            ):
                return (pos, "終場")
            if "stop" in reason_l or reason_l == "stop_loss":
                return (pos, "損切")
            if "profit" in reason_l or reason_l == "take_profit":
                return (pos, "利確")
            return (pos, "リスク決")
        if side == "BUY":
            return ("ロング", "建")
        if side == "SELL":
            return ("ショート", "建")
    return ("—", "—")


def _ledger_item(ev: TradeAnalyticsEvent) -> dict[str, Any]:
    """取引台帳1行分の表示用 dict。"""
    kind_labels = {
        "ORDER_CREATED": "注文",
        "ORDER_FILLED": "約定",
        "STOP_LOSS_TRIGGERED": "損切",
        "TAKE_PROFIT_TRIGGERED": "利確",
        "SESSION_CLOSE_TRIGGERED": "終場",
        "STRATEGY_EXIT_TRIGGERED": "戦略決",
    }
    position_side, action = _ledger_position_and_action(ev)
    return {
        "at": ev.created_at.isoformat(),
        "kind": kind_labels.get(ev.event_type, ev.event_type),
        "event_type": ev.event_type,
        "symbol": ev.symbol,
        "side": ev.side,
        "position_side": position_side,
        "action": action,
        "qty": float(ev.qty) if ev.qty is not None else None,
        "strategy_name": ev.strategy_name,
        "message": ev.message,
    }


def _symbol_recommendation(sl: int, tp: int, tp_rate: Optional[float]) -> str:
    """銘柄向けの簡易提案文を返す。"""
    exits = sl + tp
    if exits < 3:
        return "keep_watch"
    if tp_rate is not None and tp_rate < 35:
        return "consider_remove"
    if tp_rate is not None and tp_rate >= 55:
        return "keep_priority"
    return "keep"


def _strategy_recommendation(sl: int, tp: int, tp_rate: Optional[float]) -> str:
    """戦略向けの簡易提案文を返す。"""
    exits = sl + tp
    if exits < 3:
        return "keep_watch"
    if tp_rate is not None and tp_rate < 35:
        return "tighten_filters"
    if tp_rate is not None and tp_rate >= 55:
        return "keep_priority"
    return "keep"
