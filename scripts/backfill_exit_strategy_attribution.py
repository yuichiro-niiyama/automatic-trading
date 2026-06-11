"""損切・利確イベントに欠落している戦略名を、直前の BUY 注文から復元する（LLM/運用メンテ用）。

使い方:
  task analytics:backfill-exit-strategy
  docker compose exec api python scripts/backfill_exit_strategy_attribution.py --dry-run
"""
from typing import Optional

from __future__ import annotations

import argparse
import os
import sys

sys.path.insert(0, os.getcwd())

from app.core.database import SessionLocal, ensure_session_factory
from app.models import audit_log, bot_setting, paper_position, strategy_config  # noqa: F401
from app.models import strategy_set, system_setting, trade_analytics_event, user, watchlist_item  # noqa: F401
from app.models.trade_analytics_event import TradeAnalyticsEvent

EXIT_EVENT_TYPES = ("STOP_LOSS_TRIGGERED", "TAKE_PROFIT_TRIGGERED")


def _find_entry_order(db, exit_evt: TradeAnalyticsEvent) -> Optional[TradeAnalyticsEvent]:
    """同一銘柄で、決済時刻以前の直近 BUY 注文を返す。"""
    return (
        db.query(TradeAnalyticsEvent)
        .filter(
            TradeAnalyticsEvent.symbol == exit_evt.symbol,
            TradeAnalyticsEvent.event_type == "ORDER_CREATED",
            TradeAnalyticsEvent.side == "BUY",
            TradeAnalyticsEvent.strategy_name.isnot(None),
            TradeAnalyticsEvent.created_at <= exit_evt.created_at,
        )
        .order_by(TradeAnalyticsEvent.created_at.desc())
        .first()
    )


def backfill(*, dry_run: bool) -> int:
    ensure_session_factory()
    db = SessionLocal()
    updated = 0
    skipped = 0
    try:
        exits = (
            db.query(TradeAnalyticsEvent)
            .filter(
                TradeAnalyticsEvent.event_type.in_(EXIT_EVENT_TYPES),
                TradeAnalyticsEvent.strategy_name.is_(None),
            )
            .order_by(TradeAnalyticsEvent.created_at)
            .all()
        )
        print(f"対象: strategy_name が NULL の損切・利確 {len(exits)} 件")
        for exit_evt in exits:
            entry = _find_entry_order(db, exit_evt)
            if entry is None:
                skipped += 1
                print(
                    f"  SKIP {exit_evt.event_type} {exit_evt.symbol} "
                    f"@ {exit_evt.created_at.isoformat()} — 直前 BUY 注文なし",
                )
                continue
            print(
                f"  {'[dry-run] ' if dry_run else ''}UPDATE {exit_evt.event_type} "
                f"{exit_evt.symbol} -> {entry.strategy_name}",
            )
            if not dry_run:
                exit_evt.strategy_name = entry.strategy_name
                exit_evt.strategy_type = entry.strategy_type
                details = dict(exit_evt.details or {})
                details["strategy_name"] = entry.strategy_name
                if entry.strategy_type:
                    details["strategy_type"] = entry.strategy_type
                exit_evt.details = details
            updated += 1
        if not dry_run and updated:
            db.commit()
        print(f"\n完了: 更新 {updated} 件 / スキップ {skipped} 件")
        return updated
    finally:
        db.close()


def main() -> None:
    parser = argparse.ArgumentParser(description="損切・利確の戦略名バックフィル")
    parser.add_argument("--dry-run", action="store_true", help="更新せずプレビューのみ")
    args = parser.parse_args()
    backfill(dry_run=args.dry_run)


if __name__ == "__main__":
    main()
