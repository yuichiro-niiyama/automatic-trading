"""分析DBのロット紐付け・決済記録の修復。TradeAnalyticsService から切り出した。"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import TYPE_CHECKING, Optional

from app.models.trade_analytics_event import TradeAnalyticsEvent
from app.services.analytics.position_lot_linking import (
    closed_lots_from_exit,
    entry_lot_id,
    match_round_trips_by_lots,
    plan_closed_lots,
)

if TYPE_CHECKING:
    from app.services.analytics.service import TradeAnalyticsService


class TradeAnalyticsMaintenance:
    """trade_analytics_events のロット紐付け修復を担当する。"""

    def __init__(self, service: TradeAnalyticsService) -> None:
        self._service = service

    @property
    def db(self):
        return self._service.db

    @property
    def repo(self):
        return self._service.repo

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
            direction = self._service.close_direction(ex)
            if not direction or not ex.symbol:
                continue
            entries = [
                e for e in (long_entries if direction == "long" else short_entries)
                if e.symbol == ex.symbol and e.created_at and ex.created_at and e.created_at <= ex.created_at
            ]
            prior_exits = [
                e for e in exits
                if e.symbol == ex.symbol
                and self._service.close_direction(e) == direction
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
        short_exits = [e for e in exit_events if self._service.close_direction(e) == "short"]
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
                exit_key = self._service.order_idempotency_key(
                    "STRATEGY_EXIT_TRIGGERED", buy.broker_order_id or "",
                )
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
                self._service.record(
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
        long_exits = [e for e in exit_events if self._service.close_direction(e) == "long"]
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

    def repair_exit_strategy_attribution(self, *, since: Optional[datetime] = None) -> int:
        """戦略名欠落の決済イベントに、直前のエントリー戦略を書き戻す。"""
        since = since or (datetime.now(timezone.utc) - timedelta(days=30))
        repaired = 0
        for ev in self.repo.list_exit_events_chronological(since=since, limit=500):
            if ev.strategy_name:
                continue
            looked = (
                self._service.lookup_entry_strategy(ev.symbol or "", before=ev.created_at)
                if ev.symbol
                else None
            )
            name = self._service.resolve_exit_strategy_name(ev, fallback_lookup=looked)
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
            fill_key = self._service.order_idempotency_key("ORDER_FILLED", row.broker_order_id)
            if self.repo.exists_by_idempotency_key(fill_key):
                continue
            fill_at = row.created_at
            if fill_at.tzinfo is None:
                fill_at = fill_at.replace(tzinfo=timezone.utc)
            self._service.record(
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
