---
description: >-
  trade_analytics_events を集計し銘柄・戦略・パラメータの定期評価と改善案を出す。
  戦略評価、チューニング、銘柄見直し、利確率、analytics:tuning、
  パフォーマンスレビュー、定期レビューの依頼時に使用する。
---

# Strategy Review（定期戦略評価）

## 役割分担

1. **team-manager** — タスクボード作成。実装しない。
2. **us-day-trader** — データ解釈・銘柄/戦略/パラメータ提案（Haiku 可）。
3. **Owner** — 本番・銘柄変更・リスク変更の承認。
4. **system-engineer** — 承認後の DB/API/設定変更のみ（`cost-plan` → `safe-implement`）。
5. **team-tester** — `task analytics:tuning` 再実行で検証。

フロー: Manager → Trader → Owner 承認 → SE → Tester → `targeted-review` → `ship-note`

## 前提

- 正データ: `trade_analytics_events`
- 集計: `TradeAnalyticsService.build_tuning_summary`（`app/services/trade_analytics_service.py`）
- 閾値（exits ≥ 3）:
  - `tp_rate < 35%` → 銘柄 `consider_remove` / 戦略 `tighten_filters`
  - `tp_rate ≥ 55%` → `keep_priority`
  - exits < 3 → `keep_watch`
- `.env` / API キーは読まない

## 評価手順

### 1. データ収集

```bash
docker compose exec -T api python scripts/analyze_tuning_data.py --days 30
docker compose exec -T api python scripts/analyze_tuning_data.py --days 90
```

`GET /api/analytics/tuning-summary?days=30`

銘柄×戦略決済・ORDER_REJECTED 理由・有効セット/銘柄/パラメータ・`bot_settings` を SQL で確認（詳細クエリは `.cursor/skills/strategy-review/SKILL.md` と同一）。

### 2. 診断

- 全体利確率 vs 損益分岐（例: SL1% / TP1.5% → 約40%必要）
- 銘柄別・戦略別・クロス集計
- `ORDER_REJECTED` 多数 → ポジション上限は正常。シグナル過多ならフィルタ強化
- データ期間 < 2週間 → 大変更は保留

### 3. 提案（us-day-trader）

出力: **現状診断 / 銘柄提案 / 戦略提案 / リスク調整 / 次サイクル**

パラメータ候補:
- VWAP: `deviation_sigma`, `trend_window`, `volume_multiplier`, `max_atr_pct`
- ORB: `opening_minutes`, `trend_window`, `volume_multiplier`

### 4. 実装

- **既存 strategy_configs は更新しない**（analytics の strategy_name と整合）
- 新 `StrategyConfig`（`… v2`）+ 新 `StrategySet` を作成し activate。旧セットは無効化して残す
- 整数株・USD枠: `qty × 株価 <= base_capital(USD) × max_capital_per_symbol_pct` を満たす銘柄のみ
- `task strategy:apply-review` が上記を実装

## 銘柄選定指針

- 注文サイズは `order_notional_usd`（例: 50）または `use_symbol_budget`（base_capital USD × 30%）
- 基準元本 $320（5万円÷160円/USD）。株数は `resolve_order_qty` で自動計算（AMD $466 + $50 → 約0.11株）
- 戦略セットは複数戦略が前提（VWAP+ORB 等）。1つだけはデータ判断であり仕様制限ではない
- ORB: 朝トレンド銘柄。暗号連動高ボラは不利になりやすい
- 暗号連動＋EV 高ボラの集中は避ける

Owner が専門家判断を委任した場合は承認待ちにせず方針確定→`task strategy:apply-review` で反映。

## 定期サイクル

| 頻度 | 内容 |
|------|------|
| 毎週 | `analytics:tuning` |
| 2週間 | 銘柄×戦略 SQL、`verify:signals` |
| 月次 | 銘柄リスト・リスク見直し |

## 関連

`scripts/analyze_tuning_data.py`, `Taskfile.yml`（`analytics:tuning`）, `.docs/operations.md`

Cursor 版の詳細手順: `.cursor/skills/strategy-review/SKILL.md`
