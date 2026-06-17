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
        """Args:
            service: 親 TradeAnalyticsService（db / repo / record を共有）。
        """
        self._service = service

    @property
    def db(self):
        """Returns:
            親サービスの SQLAlchemy セッション。
        """
        return self._service.db

    @property
    def repo(self):
        """Returns:
            親サービスの TradeAnalyticsRepository。
        """
        return self._service.repo

    def repair_exit_lot_links(self, *, since: Optional[datetime] = None) -> int:
        """closed_lots 未設定の決済イベントへ、ロット紐付けを遡及付与する。

        Args:
            since: 修復対象の開始時刻。None のとき直近 30 日。

        Returns:
            closed_lots を付与した決済イベント件数。
        """
        since = since or (datetime.now(timezone.utc) - timedelta(days=30))
        long_entries = self.repo.list_long_entry_fills_chronological(since=since, limit=500)
        short_entries = self.repo.list_short_entry_fills_chronological(since=since, limit=500)
        exits = self.repo.list_exit_events_chronological(since=since, limit=500)
        repaired = 0
        for ex in exits:
            # 既に closed_lots がある決済はスキップ
            if closed_lots_from_exit(ex):
                continue
            direction = self._service.close_direction(ex)
            if not direction or not ex.symbol:
                continue
            # 決済時刻以前の同一銘柄・同一方向の建玉のみ対象
            entries = [
                e for e in (long_entries if direction == "long" else short_entries)
                if e.symbol == ex.symbol and e.created_at and ex.created_at and e.created_at <= ex.created_at
            ]
            # 当該決済より前の決済で既に充当された分を考慮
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
        """買戻しがロング建玉として誤記録されたケースを修復する（ブローカー遅延起因）。

        Args:
            since: 修復対象の開始時刻。None のとき直近 7 日。

        Returns:
            補完した STRATEGY_EXIT_TRIGGERED イベント件数。
        """
        since = since or (datetime.now(timezone.utc) - timedelta(days=7))
        # 先に closed_lots を整備してから未突合ショート建玉を探す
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
            # ショート建玉後の BUY 約定を探し、カバー意図でなければ決済イベントを補完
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
        """終場決済で紐付け漏れしたロング建玉を closed_lots に追記する。

        Args:
            since: 修復対象の開始時刻。None のとき直近 7 日。

        Returns:
            closed_lots を追記した SESSION_CLOSE_TRIGGERED 件数。
        """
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
            # 建玉後・同一銘柄の終場決済へ closed_lots を追記
            for sc in sorted(session_closes, key=lambda e: e.created_at or datetime.min.replace(tzinfo=timezone.utc)):
                if sc.symbol != ent.symbol or not sc.created_at or sc.created_at < ent.created_at:
                    continue
                details = dict(sc.details or {})
                lots = list(details.get("closed_lots") or [])
                # 既に当該ロットが紐付いていれば次の未突合へ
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
        """戦略名欠落の決済イベントに、直前のエントリー戦略を書き戻す。

        Args:
            since: 修復対象の開始時刻。None のとき直近 30 日。

        Returns:
            strategy_name を補完した決済イベント件数。
        """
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
        """ORDER_CREATED 済み・ORDER_FILLED 未記録のエントリー注文に約定イベントを補完する。

        Args:
            since: 修復対象の開始時刻。None のとき全期間。

        Returns:
            補完した ORDER_FILLED イベント件数。
        """
        created_rows = self.repo.list_events(
            event_type="ORDER_CREATED",
            since=since,
            limit=500,
        )
        repaired = 0
        for row in created_rows:
            # 決済注文（close_reason 付き）は対象外
            if row.details and row.details.get("close_reason"):
                continue
            if not row.broker_order_id:
                continue
            fill_key = self._service.order_idempotency_key("ORDER_FILLED", row.broker_order_id)
            if self.repo.exists_by_idempotency_key(fill_key):
                continue
            # 約定は注文より 1ms 後として記録（台帳ソート整合）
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
        """分析DBのロット紐付け修復を一括実行する（メンテナンス専用。GET API からは呼ばない）。

        Args:
            since: 修復対象の開始時刻。None のとき直近 30 日。
            include_legacy_repairs: True のときカバー誤記録・終場孤児修復も実行。

        Returns:
            修復種別ごとの件数 dict。
        """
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
