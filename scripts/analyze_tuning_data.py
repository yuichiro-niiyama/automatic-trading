"""蓄積した取引分析データから銘柄・戦略の調整案を表示する。

データは Bot 運用中に自動記録されます。手動の取り込みは不要です。

使い方:
  task analytics:tuning
  task analytics:tuning DAYS=60
"""
from __future__ import annotations

import argparse
import os
import sys

sys.path.insert(0, os.getcwd())

from app.core.database import SessionLocal, ensure_session_factory
from app.models import audit_log, bot_setting, paper_position, strategy_config  # noqa: F401
from app.models import strategy_set, system_setting, trade_analytics_event, user, watchlist_item  # noqa: F401
from app.services.analytics.service import TradeAnalyticsService, resolve_period_since

RECOMMENDATION_JA = {
    "keep_watch": "様子見（データ不足）",
    "keep_priority": "優先維持（利確率が高い）",
    "consider_remove": "監視リストから外す候補",
    "keep": "現状維持",
    "tighten_filters": "フィルタ強化・パラメータ厳格化",
}


def print_summary(days: int) -> None:
    """チューニングサマリを日本語で表示する。"""
    ensure_session_factory()
    db = SessionLocal()
    try:
        svc = TradeAnalyticsService(db)
        period = "7d" if days <= 7 else "30d"
        repaired = svc.run_lot_link_maintenance()
        if any(repaired.values()):
            db.commit()
            print(f"（メンテ: {repaired}）")
        summary = svc.build_tuning_summary(period=period, days=days)
        print(f"=== 取引分析（{summary['period_label']} / since {summary['since']}）===")
        totals = summary.get("totals", {})
        print(f"総イベント数: {summary['total_events']}")
        print(
            f"エントリー={totals.get('entries', 0)} 約定={totals.get('entries_filled', 0)} / "
            f"決済={totals.get('total_exits', 0)} "
            f"(損切={totals.get('stop_loss', 0)} 利確={totals.get('take_profit', 0)} "
            f"終場={totals.get('session_close', 0)})\n"
        )

        print("--- 銘柄別 ---")
        for row in summary["by_symbol"]:
            rec = RECOMMENDATION_JA.get(row["recommendation"], row["recommendation"])
            tp = row["tp_rate_pct"]
            tp_s = f"{tp}%" if tp is not None else "N/A"
            print(
                f"  {row['symbol']}: エントリー={row['entries']} 約定={row['entries_filled']} "
                f"損切={row['stop_loss']} 利確={row['take_profit']} 終場={row['session_close']} "
                f"決済計={row['total_exits']} → {rec}"
            )

        print("\n--- 戦略別 ---")
        for row in summary["by_strategy"]:
            rec = RECOMMENDATION_JA.get(row["recommendation"], row["recommendation"])
            tp = row["tp_rate_pct"]
            tp_s = f"{tp}%" if tp is not None else "N/A"
            print(
                f"  {row['strategy_name']}: エントリー={row['entries']} 約定={row['entries_filled']} "
                f"損切={row['stop_loss']} 利確={row['take_profit']} 利確率={tp_s} → {rec}"
            )

        remove = [r["symbol"] for r in summary["by_symbol"] if r["recommendation"] == "consider_remove"]
        keep = [r["symbol"] for r in summary["by_symbol"] if r["recommendation"] == "keep_priority"]
        if remove:
            print(f"\n提案: 監視から外す候補 → {', '.join(remove)}")
        if keep:
            print(f"提案: 優先維持 → {', '.join(keep)}")
        for note in summary.get("notes", []):
            print(f"※ {note}")
        print("\nUI/API: GET http://localhost:8000/api/analytics/tuning-summary")
    finally:
        db.close()


def run_repair(days: int) -> None:
    """ロット紐付け修復のみ実行する（集計表示はしない）。"""
    ensure_session_factory()
    db = SessionLocal()
    try:
        since, _, _ = resolve_period_since("30d", days=days)
        counts = TradeAnalyticsService(db).run_lot_link_maintenance(since=since)
        db.commit()
        print(counts)
    finally:
        db.close()


def main() -> None:
    parser = argparse.ArgumentParser(description="取引分析データからチューニング案を表示")
    parser.add_argument("--days", type=int, default=30, help="集計日数（デフォルト30）")
    parser.add_argument(
        "--repair-only",
        action="store_true",
        help="ロット紐付け修復のみ実行し、集計は表示しない",
    )
    args = parser.parse_args()
    if args.repair_only:
        run_repair(args.days)
        return
    print_summary(args.days)


if __name__ == "__main__":
    main()
