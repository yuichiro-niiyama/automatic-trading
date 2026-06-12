"""未突合の幽霊建玉ログ（ORDER_CREATED / ORDER_FILLED）を削除する。

使い方:
  docker compose exec api python scripts/prune_orphan_analytics_entries.py --dry-run
  docker compose exec api python scripts/prune_orphan_analytics_entries.py
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime, timezone

sys.path.insert(0, os.getcwd())

from app.core.database import SessionLocal, ensure_session_factory
from app.models import audit_log, bot_setting, paper_position, strategy_config  # noqa: F401
from app.models import strategy_set, system_setting, trade_analytics_event, user, watchlist_item  # noqa: F401
from app.services.trade_analytics_service import TradeAnalyticsService


def main() -> None:
    parser = argparse.ArgumentParser(description="幽霊建玉分析ログを削除")
    parser.add_argument("--dry-run", action="store_true", help="削除せず一覧のみ")
    parser.add_argument("--since", default="2026-01-01", help="対象開始日 (UTC)")
    args = parser.parse_args()

    ensure_session_factory()
    since = datetime.fromisoformat(args.since).replace(tzinfo=timezone.utc)
    db = SessionLocal()
    try:
        svc = TradeAnalyticsService(db)
        result = svc.prune_orphan_entry_logs(since=since, dry_run=args.dry_run)
        print(json.dumps(result, ensure_ascii=False, indent=2))
    finally:
        db.close()


if __name__ == "__main__":
    main()
