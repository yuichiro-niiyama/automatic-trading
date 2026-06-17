"""取引分析イベントの記録とチューニング集計。"""

import logging
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Optional, Any, Union

from sqlalchemy.orm import Session

from app.models.trade_analytics_event import TradeAnalyticsEvent
from app.repositories.trade_analytics_repository import TradeAnalyticsRepository
from app.services.analytics.constants import (
    PeriodKey,
    UNMATCHED_ENTRY_EXPLANATION,
    resolve_period_since,
)
from app.services.analytics.maintenance import TradeAnalyticsMaintenance
from app.services.analytics.position_lot_linking import (
    open_lot_qty,
    plan_closed_lots,
)
from app.services.analytics.trip_analysis import (
    close_direction as trip_close_direction,
    direction_summary_block,
    entry_direction as trip_entry_direction,
    match_round_trips as trip_match_round_trips,
)
from app.services.analytics.tuning_summary import build_tuning_summary as build_tuning_summary_impl
from app.services.analytics.tuning_summary import ledger_item
from app.services.analytics.tuning_summary import (
    strategy_recommendation as _strategy_recommendation,
    symbol_recommendation as _symbol_recommendation,
)

logger = logging.getLogger(__name__)

# 後方互換の re-export（scripts / tests が service から import する）
__all__ = [
    "PeriodKey",
    "TradeAnalyticsService",
    "UNMATCHED_ENTRY_EXPLANATION",
    "ledger_item",
    "resolve_period_since",
]

# テスト互換: _ledger_item エイリアス
_ledger_item = ledger_item


class TradeAnalyticsService:
    """戦略チューニング用データの記録・集計。記録失敗は取引処理を止めない。"""

    def __init__(self, db: Session) -> None:
        """Args:
            db: SQLAlchemy セッション。
        """
        self.db = db
        self.repo = TradeAnalyticsRepository(db)
        self._maintenance = TradeAnalyticsMaintenance(self)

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
        """分析イベントを1件記録する。idempotency_key 重複時はスキップ。失敗時は None。

        Args:
            event_type: イベント種別（ORDER_FILLED 等）。
            symbol: 銘柄コード。
            strategy_name: 戦略名。
            strategy_type: 戦略種別。
            signal: シグナル種別。
            side: BUY / SELL。
            qty: 数量。
            price: 価格。
            change_pct: 変化率。
            score: スコア。
            trading_mode: paper / live。
            broker_order_id: ブローカー注文 ID。
            idempotency_key: 重複防止キー。
            message: 表示メッセージ。
            details: 追加 JSON。
            created_at: 記録時刻（省略時は DB デフォルト）。

        Returns:
            作成された TradeAnalyticsEvent。重複・失敗時は None。
        """
        try:
            # 同一 idempotency_key の二重記録を防ぐ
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
        """同一分・同一銘柄・同一戦略のシグナル重複を防ぐキー。

        Args:
            signal: SIGNAL_BUY 等。
            symbol: 銘柄コード。
            strategy_name: 戦略名。
            minute_key: 分単位の時刻キー。

        Returns:
            idempotency_key 文字列。
        """
        return f"SIGNAL:{signal}:{symbol}:{strategy_name}:{minute_key}"

    @staticmethod
    def order_idempotency_key(event_type: str, broker_order_id: str) -> str:
        """注文イベントの重複を防ぐキー。

        Args:
            event_type: ORDER_CREATED / ORDER_FILLED 等。
            broker_order_id: ブローカー注文 ID。

        Returns:
            idempotency_key 文字列。
        """
        return f"{event_type}:{broker_order_id}"

    @staticmethod
    def exit_idempotency_key(event_type: str, position_id: str) -> str:
        """損切・利確の重複記録を防ぐキー。

        Args:
            event_type: STOP_LOSS_TRIGGERED 等。
            position_id: ポジション識別子。

        Returns:
            idempotency_key 文字列。
        """
        return f"{event_type}:{position_id}"

    @staticmethod
    def session_close_idempotency_key(broker_order_id: str) -> str:
        """終場決済の重複記録を防ぐキー。

        Args:
            broker_order_id: ブローカー注文 ID。

        Returns:
            idempotency_key 文字列。
        """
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
        """ブローカー直発注（リスク決済・終場決済等）の注文イベントを記録する。

        Args:
            symbol: 銘柄コード。
            side: BUY / SELL。
            qty: 数量。
            broker_order_id: ブローカー注文 ID。
            status: 注文ステータス（FILLED 等）。
            trading_mode: paper / live。
            strategy_name: エントリー戦略名。
            strategy_type: 戦略種別。
            price: 約定価格。
            close_reason: 決済理由（終場・損切等）。
            created_at: 記録時刻。
        """
        details: dict[str, Any] = {
            "broker_order_id": broker_order_id,
            "status": status,
        }
        if close_reason:
            details["close_reason"] = close_reason
        # ORDER_CREATED を先に記録（idempotency_key で重複防止）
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
        # 約定済みなら ORDER_FILLED も記録（CREATED より 1ms 後）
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
        """終場前の自動決済を分析イベントとして記録する（エントリー戦略に帰属）。

        Args:
            symbol: 銘柄コード。
            side: 決済方向（ロング決済=SELL）。
            qty: 数量。
            broker_order_id: ブローカー注文 ID。
            status: 注文ステータス。
            trading_mode: paper / live。
            reason: 終場決済理由。
            strategy_name: エントリー戦略名。
            strategy_type: 戦略種別。
            price: 約定価格。
            created_at: 記録時刻。
        """
        base_at = created_at or datetime.now(timezone.utc)
        if base_at.tzinfo is None:
            base_at = base_at.replace(tzinfo=timezone.utc)
        close_direction = "long" if (side or "").upper() == "SELL" else "short"
        # 閉じる建玉ロットを事前計算して closed_lots に保存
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
        # 方向に応じてエントリー約定を時系列取得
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
        # エントリー − 決済の差分で未決済ロット株数を算出
        return open_lot_qty(entries, exits)

    def repair_exit_lot_links(self, *, since: Optional[datetime] = None) -> int:
        """closed_lots 未設定の決済イベントへ、ロット紐付けを遡及付与する（Maintenance へ委譲）。

        Args:
            since: 修復対象の開始時刻。

        Returns:
            修復件数。
        """
        # Maintenance モジュールへ委譲（DB 更新はそちらで実施）
        return self._maintenance.repair_exit_lot_links(since=since)

    def repair_misclassified_cover_fills(self, *, since: Optional[datetime] = None) -> int:
        """買戻し誤記録の修復（Maintenance へ委譲）。

        Args:
            since: 修復対象の開始時刻。

        Returns:
            修復件数。
        """
        return self._maintenance.repair_misclassified_cover_fills(since=since)

    def repair_session_close_orphans(self, *, since: Optional[datetime] = None) -> int:
        """終場決済の紐付け漏れ修復（Maintenance へ委譲）。

        Args:
            since: 修復対象の開始時刻。

        Returns:
            修復件数。
        """
        return self._maintenance.repair_session_close_orphans(since=since)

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
        long_entries = self.repo.list_long_entry_fills_chronological(since=since, limit=limit)
        short_entries = self.repo.list_short_entry_fills_chronological(since=since, limit=limit)
        exit_events = self.repo.list_exit_events_chronological(since=since, limit=limit)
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
        removed = self.repo.delete_entry_order_events_by_broker_order_ids(lot_ids)
        return {
            "dry_run": False,
            "orphan_lot_count": len(lot_ids),
            "orphan_lot_ids": lot_ids,
            "events_removed": removed,
            "orphans": preview,
        }

    def repair_exit_strategy_attribution(self, *, since: Optional[datetime] = None) -> int:
        """戦略名欠落の決済イベント修復（Maintenance へ委譲）。

        Args:
            since: 修復対象の開始時刻。

        Returns:
            修復件数。
        """
        return self._maintenance.repair_exit_strategy_attribution(since=since)

    @staticmethod
    def close_direction(ev: TradeAnalyticsEvent) -> Optional[str]:
        """決済方向判定（trip_analysis へ委譲）。

        Args:
            ev: 決済または約定イベント。

        Returns:
            "long" / "short" / None。
        """
        return trip_close_direction(ev)

    @staticmethod
    def entry_direction(ent: TradeAnalyticsEvent) -> str:
        """建玉方向（trip_analysis へ委譲）。

        Args:
            ent: エントリー約定イベント。

        Returns:
            "long" または "short"。
        """
        return trip_entry_direction(ent)

    @staticmethod
    def match_round_trips(
        entry_fills: list[TradeAnalyticsEvent],
        exit_events: list[TradeAnalyticsEvent],
        *,
        direction: str = "long",
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        """建玉ロットIDで決済と突合する（trip_analysis へ委譲）。

        Args:
            entry_fills: エントリー約定一覧。
            exit_events: 決済イベント一覧。
            direction: "long" または "short"。

        Returns:
            (matched_trips, unmatched_entries) のタプル。
        """
        return trip_match_round_trips(entry_fills, exit_events, direction=direction)

    @staticmethod
    def _filter_exits_for_direction(
        exit_events: list[TradeAnalyticsEvent],
        direction: str,
    ) -> list[TradeAnalyticsEvent]:
        """テスト互換: 指定方向の決済のみ返す。

        Args:
            exit_events: 決済イベント一覧。
            direction: "long" または "short"。

        Returns:
            フィルタ済み決済イベントリスト。
        """
        from app.services.analytics.trip_analysis import filter_exits_for_direction
        return filter_exits_for_direction(exit_events, direction)

    @staticmethod
    def _direction_summary_block(
        direction: str,
        entry_fills: list[TradeAnalyticsEvent],
        exit_events: list[TradeAnalyticsEvent],
    ) -> dict[str, Any]:
        """テスト互換: ロング/ショート片側の集計ブロック。

        Args:
            direction: "long" または "short"。
            entry_fills: エントリー約定一覧。
            exit_events: 決済イベント一覧。

        Returns:
            集計ブロック dict。
        """
        return direction_summary_block(direction, entry_fills, exit_events)

    def repair_missing_entry_fills(self, *, since: Optional[datetime] = None) -> int:
        """ORDER_FILLED 未記録エントリーの補完（Maintenance へ委譲）。

        Args:
            since: 修復対象の開始時刻。

        Returns:
            補完件数。
        """
        return self._maintenance.repair_missing_entry_fills(since=since)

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
        """指定期間のイベント一覧を返す。

        Args:
            event_type: フィルタするイベント種別。None は全種別。
            symbol: 銘柄コードフィルタ。
            strategy_name: 戦略名フィルタ。
            period: 固定期間キー。
            days: period 未指定時の日数。
            limit: 取得上限。

        Returns:
            TradeAnalyticsEvent のリスト。
        """
        since, _, _ = resolve_period_since(period, days=days)
        # リポジトリ経由で期間・種別フィルタ済みイベントを取得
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

    def run_lot_link_maintenance(
        self,
        *,
        since: Optional[datetime] = None,
        include_legacy_repairs: bool = True,
    ) -> dict[str, int]:
        """分析DBのロット紐付け修復を一括実行する（Maintenance へ委譲）。

        Args:
            since: 修復対象の開始時刻。
            include_legacy_repairs: レガシー修復を含めるか。

        Returns:
            修復種別ごとの件数 dict。
        """
        return self._maintenance.run_lot_link_maintenance(
            since=since, include_legacy_repairs=include_legacy_repairs,
        )

    def build_tuning_summary(
        self,
        *,
        period: Optional[PeriodKey] = None,
        days: int = 30,
    ) -> dict[str, Any]:
        """銘柄・戦略別の集計と調整提案を返す（tuning_summary へ委譲）。

        Args:
            period: 固定期間キー。
            days: period 未指定時の日数。

        Returns:
            チューニングサマリ dict。
        """
        return build_tuning_summary_impl(self, period=period, days=days)
