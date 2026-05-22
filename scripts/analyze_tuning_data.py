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
from app.services.trade_analytics_service import TradeAnalyticsService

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
        summary = TradeAnalyticsService(db).build_tuning_summary(days=days)
        print(f"=== チューニング分析（過去{summary['days']}日 / since {summary['since']}）===")
        print(f"総イベント数: {summary['total_events']}\n")

        print("--- 銘柄別 ---")
        for row in summary["by_symbol"]:
            rec = RECOMMENDATION_JA.get(row["recommendation"], row["recommendation"])
            tp = row["tp_rate_pct"]
            tp_s = f"{tp}%" if tp is not None else "N/A"
            print(
                f"  {row['symbol']}: SL={row['stop_loss']} TP={row['take_profit']} "
                f"利確率={tp_s} シグナル={row['signals']} 注文={row['orders']} → {rec}"
            )

        print("\n--- 戦略別 ---")
        for row in summary["by_strategy"]:
            rec = RECOMMENDATION_JA.get(row["recommendation"], row["recommendation"])
            tp = row["tp_rate_pct"]
            tp_s = f"{tp}%" if tp is not None else "N/A"
            print(
                f"  {row['strategy_name']}: SL={row['stop_loss']} TP={row['take_profit']} "
                f"利確率={tp_s} シグナル={row['signals']} 注文={row['orders']} → {rec}"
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


def main() -> None:
    parser = argparse.ArgumentParser(description="取引分析データからチューニング案を表示")
    parser.add_argument("--days", type=int, default=30, help="集計日数（デフォルト30）")
    args = parser.parse_args()
    print_summary(args.days)


if __name__ == "__main__":
    main()
