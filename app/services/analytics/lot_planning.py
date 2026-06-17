"""建玉ロット計画・未突合エントリー収集。TradeAnalyticsService から切り出した。"""

from datetime import datetime, timedelta, timezone
from typing import TYPE_CHECKING, Any, Optional

from app.models.trade_analytics_event import TradeAnalyticsEvent
from app.services.analytics.constants import UNMATCHED_ENTRY_EXPLANATION
from app.services.analytics.position_lot_linking import (
    open_lot_qty,
    plan_closed_lots,
)
from app.services.analytics.trip_analysis import (
    close_direction as trip_close_direction,
    direction_summary_block,
)

if TYPE_CHECKING:
    from app.services.analytics.service import TradeAnalyticsService


class TradeAnalyticsLotPlanner:
    """建玉ロットの計画・未突合エントリー管理を担当する。"""

    def __init__(self, owner: "TradeAnalyticsService") -> None:
        """Args:
            owner: 分析サービスファサード（repo へのアクセス用）。

        Returns:
            None。
        """
        self._owner = owner

    def plan_closed_lots_for_symbol(
        self,
        *,
        symbol: str,
        direction: str,
        close_qty: float,
        before: Optional[datetime] = None,
        lookback_days: int = 7,
    ) -> list[dict[str, Any]]:
        """決済記録前に、閉じる建玉ロット（entry broker_order_id）を計算する。

        Args:
            symbol: 銘柄コード。
            direction: "long" または "short"。
            close_qty: 閉じる株数。
            before: この時刻より前の建玉・決済のみ対象。
            lookback_days: 遡及参照日数。

        Returns:
            closed_lots 形式の dict リスト。
        """
        if close_qty <= 0 or not symbol:
            return []
        since = datetime.now(timezone.utc) - timedelta(days=max(lookback_days, 1))
        repo = self._owner.repo
        # 方向に応じてエントリー約定を時系列取得
        if direction == "long":
            entries = [
                e for e in repo.list_long_entry_fills_chronological(since=since, limit=500)
                if e.symbol == symbol
            ]
        else:
            entries = [
                e for e in repo.list_short_entry_fills_chronological(since=since, limit=500)
                if e.symbol == symbol
            ]
        exits = [
            e for e in repo.list_exit_events_chronological(since=since, limit=500)
            if e.symbol == symbol and trip_close_direction(e) == direction
        ]
        if before is not None:
            before_utc = before if before.tzinfo else before.replace(tzinfo=timezone.utc)
            # 決済時刻より前の建玉・決済のみを突合対象にする
            entries = [e for e in entries if e.created_at and e.created_at <= before_utc]
            exits = [e for e in exits if e.created_at and e.created_at < before_utc]
        return plan_closed_lots(entries, exits, close_qty=close_qty)

    def get_open_lot_qty(self, symbol: str, direction: str, *, lookback_days: int = 7) -> float:
        """DB 上の未決済ロット株数（ブローカー反映遅延より信頼）。

        Args:
            symbol: 銘柄コード。
            direction: "long" または "short"。
            lookback_days: 遡及参照日数。

        Returns:
            未決済株数の合計。
        """
        since = datetime.now(timezone.utc) - timedelta(days=max(lookback_days, 1))
        repo = self._owner.repo
        if direction == "long":
            entries = [
                e for e in repo.list_long_entry_fills_chronological(since=since, limit=500)
                if e.symbol == symbol
            ]
        else:
            entries = [
                e for e in repo.list_short_entry_fills_chronological(since=since, limit=500)
                if e.symbol == symbol
            ]
        exits = [
            e for e in repo.list_exit_events_chronological(since=since, limit=500)
            if e.symbol == symbol and trip_close_direction(e) == direction
        ]
        # エントリー − 決済の差分で未決済ロット株数を算出
        return open_lot_qty(entries, exits)

    def collect_unmatched_entry_lots(
        self,
        *,
        since: Optional[datetime] = None,
        limit: int = 5000,
    ) -> list[dict[str, Any]]:
        """未決済ロット（決済イベントと突合できなかった建玉）を列挙する（読み取り専用）。

        Args:
            since: 検索開始時刻。None のとき 2020-01-01 から。
            limit: 取得上限。

        Returns:
            未突合建玉 dict のリスト。
        """
        since = since or datetime(2020, 1, 1, tzinfo=timezone.utc)
        repo = self._owner.repo
        long_entries = repo.list_long_entry_fills_chronological(since=since, limit=limit)
        short_entries = repo.list_short_entry_fills_chronological(since=since, limit=limit)
        exit_events = repo.list_exit_events_chronological(since=since, limit=limit)
        # ロング・ショートそれぞれ突合して未決済を収集
        long_block = direction_summary_block("long", long_entries, exit_events)
        short_block = direction_summary_block("short", short_entries, exit_events)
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
        """幽霊建玉ログ（未突合エントリー注文）を削除する。取引・Pnl には影響しない。

        Args:
            since: 検索開始時刻。
            dry_run: True のとき削除せずプレビューのみ返す。

        Returns:
            orphan 件数・ID 一覧・削除件数（dry_run 時は events_removed なし）。
        """
        unmatched = self.collect_unmatched_entry_lots(since=since)
        # 未突合建玉の broker_order_id を一意に収集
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
        removed = self._owner.repo.delete_entry_order_events_by_broker_order_ids(lot_ids)
        return {
            "dry_run": False,
            "orphan_lot_count": len(lot_ids),
            "orphan_lot_ids": lot_ids,
            "events_removed": removed,
            "orphans": preview,
        }

    def lookup_entry_strategy(
        self,
        symbol: str,
        *,
        lookback_days: int = 7,
        before: Optional[datetime] = None,
    ) -> Optional[dict[str, Optional[str]]]:
        """損切・利確時にエントリー戦略を復元する（再起動後フォールバック）。

        Args:
            symbol: 銘柄コード。
            lookback_days: 遡及参照日数。
            before: この時刻より前の最新エントリーを探す。

        Returns:
            strategy_name / strategy_type を含む dict。見つからない場合 None。
        """
        since = datetime.now(timezone.utc) - timedelta(days=max(lookback_days, 1))
        if before is not None:
            before_utc = before if before.tzinfo else before.replace(tzinfo=timezone.utc)
            since = min(since, before_utc - timedelta(days=lookback_days))
        # DB から最新エントリー戦略を逆引き（損切・利確の帰属復元用）
        name, stype = self._owner.repo.latest_entry_strategy_for_symbol(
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
        """決済イベントのエントリー戦略名を解決する。

        Args:
            event: 決済イベント。
            fallback_lookup: lookup_entry_strategy の結果。

        Returns:
            解決した戦略名。見つからない場合 None。
        """
        if event.strategy_name:
            return event.strategy_name
        details = event.details or {}
        # details 内の entry_strategy_name をフォールバックとして参照
        for key in ("entry_strategy_name", "strategy_name"):
            name = details.get(key)
            if name:
                return str(name)
        if fallback_lookup:
            return fallback_lookup.get("strategy_name")
        return None
