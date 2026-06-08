---
name: strategy-review
description: >-
  trade_analytics_events を集計し銘柄・戦略・パラメータの定期評価と改善案を出す。
  戦略評価、チューニング、銘柄見直し、利確率、analytics:tuning、
  パフォーマンスレビュー、定期レビューの依頼時に使用する。
disable-model-invocation: true
---

# Strategy Review（定期戦略評価）

## 役割分担

1. **team-manager** — タスクボード作成。実装しない。
2. **us-day-trader** — データ解釈・銘柄/戦略/パラメータ提案（Haiku 可）。
3. **Owner** — 本番・銘柄変更・リスク変更の承認。
4. **system-engineer** — 承認後の DB/API/設定変更のみ。
5. **team-tester** — `task analytics:tuning` 再実行で検証。

フロー: Manager → Trader → Owner 承認 → SE → Tester → `targeted-review` → `ship-note`

## 前提

- 正データ: `trade_analytics_events`（2026-05-20〜 自動記録）
- 集計ロジック: `app/services/trade_analytics_service.py` の `build_tuning_summary`
- 閾値（exits ≥ 3）:
  - 利確率 `tp_rate < 35%` → 銘柄 `consider_remove` / 戦略 `tighten_filters`
  - `tp_rate ≥ 55%` → `keep_priority`
  - exits < 3 → `keep_watch`（判断保留）
- `.env` / API キーは読まない

## 評価手順

### Step 1: データ収集（必須）

```bash
# コンテナ内で実行（api サービス起動時）
docker compose exec -T api python scripts/analyze_tuning_data.py --days 30
docker compose exec -T api python scripts/analyze_tuning_data.py --days 90
```

API: `GET /api/analytics/tuning-summary?days=30`

追加 SQL（銘柄×戦略の決済内訳）:

```sql
SELECT symbol, strategy_name,
  COUNT(*) FILTER (WHERE event_type='STOP_LOSS_TRIGGERED') AS sl,
  COUNT(*) FILTER (WHERE event_type='TAKE_PROFIT_TRIGGERED') AS tp
FROM trade_analytics_events
WHERE event_type IN ('STOP_LOSS_TRIGGERED','TAKE_PROFIT_TRIGGERED')
  AND created_at >= NOW() - INTERVAL '30 days'
GROUP BY symbol, strategy_name ORDER BY symbol;
```

拒否理由（シグナル過多の診断）:

```sql
SELECT message, COUNT(*) FROM trade_analytics_events
WHERE event_type='ORDER_REJECTED' AND created_at >= NOW() - INTERVAL '30 days'
GROUP BY message ORDER BY COUNT DESC LIMIT 10;
```

現行設定:

```sql
-- 有効セット・戦略パラメータ
SELECT ss.name, sc.name, sc.strategy_type, sc.parameters
FROM strategy_sets ss
JOIN strategy_set_strategies scs ON scs.strategy_set_id = ss.id AND scs.enabled
JOIN strategy_configs sc ON sc.id = scs.strategy_config_id
WHERE ss.enabled;

-- 有効銘柄
SELECT wi.symbol FROM strategy_set_symbols sss
JOIN strategy_sets ss ON ss.id = sss.strategy_set_id AND ss.enabled
JOIN watchlist_items wi ON wi.id = sss.watchlist_item_id
WHERE sss.enabled;
```

`bot_settings`: `stop_loss_pct`, `take_profit_pct`, `max_positions`, `max_daily_loss`

### Step 2: 診断チェックリスト

- [ ] 全体利確率 = TP / (SL+TP)。損切1%・利確1.5%なら損益分岐は約40%
- [ ] 銘柄別・戦略別・銘柄×戦略の tp_rate を比較
- [ ] `ORDER_REJECTED` が多い場合 → `Position limit` は正常ガード。シグナル過多はフィルタ強化のサイン
- [ ] `strategy_name` NULL の決済 → `task analytics:backfill-exit-strategy` を検討
- [ ] データ期間が短い（<2週間）なら大きな変更は保留し `keep_watch`

### Step 3: リアルタイム診断（任意）

```bash
task verify:signals
```

VWAP/ORB の vol/atr/trend フィルタで弾かれている割合を確認。

### Step 4: 提案（us-day-trader）

出力テンプレート:

```markdown
## 現状診断
- 期間 / 総イベント / 全体利確率 / 損益分岐との差

## 銘柄提案
| 銘柄 | SL | TP | 利確率 | 判定 | 理由 |
削除候補 / 維持 / 追加候補（流動性・ボラ適合）

## 戦略提案
| 戦略 | 利確率 | 判定 | パラメータ案 |
VWAP: deviation_sigma, trend_window, volume_multiplier, max_atr_pct
ORB: opening_minutes, trend_window, volume_multiplier

## リスク調整
SL/TP 比率、max_positions、max_daily_loss の根拠付き提案

## 次サイクル
- 変更内容と検証日数（推奨 5〜7 営業日）
- 再評価コマンド: `task analytics:tuning DAYS=7`
```

### Step 5: 実装境界

**既存 strategy_configs は更新しない。** `trade_analytics_events.strategy_name` と紐づくため、上書きすると過去データと現設定が混ざる。

| 変更種別 | 正しいやり方 |
|---------|-------------|
| パラメータ変更 | 新 `StrategyConfig`（例: `… v2`）を作成 |
| 銘柄・戦略の組み合わせ | 新 `StrategySet` を作成し `activate` |
| 旧セット | `enabled=false` にして履歴として残す |
| 新計測の開始 | 新 strategy_name で自然に分離。必要なら `task analytics:clear` は Owner 明示時のみ |

`task strategy:apply-review` は上記原則に従う。

### 注文サイズ（株数 vs 金額）— 両方サポート

`app/services/order_sizing.py`。moomoo は金額指定 API なし → **USD 金額から株数を換算**して `place_order`。

| パラメータ | 意味 |
|-----------|------|
| `qty` | 株数指定（従来どおり） |
| `order_notional_usd: 50` | USD 建て金額（戦略 parameters。qty と同列） |
| `base_capital: 320` | 基準元本 USD（5万円÷160）。bot_settings |

優先順位: 金額指定 > 株数。API `POST /trading/orders` も同フィールド対応。

フロント: 戦略・注文は **株数** / **金額（USD）** のみ。口座残高（資産総額・預り金）だけシステム設定の通貨表示。

### 戦略セットは複数戦略が前提

- 1セットに VWAP + ORB 等を**複数** `strategy_set_strategies` で登録するのが通常
- 取引ループは「銘柄 × セット内の各戦略」で評価する（`trading_loop.py`）
- レビューで1戦略だけにするのは**データ上の判断**（例: ORB の利確率が極端に悪い）であり、プラットフォーム制限ではない
- 再挑戦する場合は ORB も **v2 として新 StrategyConfig** で追加し、strategy_name 別に計測

一度に変えるのは **1カテゴリ**に限定し、効果測定を可能にする。

## 銘柄選定の指針

- 小額資金では **小数株** で大型株も可（qty=0.45 等）
- **VWAP 逆張り**: 高流動・日中レンジ（PLTR, AMD, AAPL 等）
- **ORB**: 朝の方向性が出やすいトレンド銘柄。暗号連動高ボラ（MARA, RIOT）は両戦略とも不利になりやすい
- **避ける組み合わせ**: 暗号連動＋EV高ボラのみの集中
- 候補は `watchlist_items` に登録済みか確認後、戦略セットに紐付け

## 意思決定

Owner が「専門家に任せる」と指示した場合、us-day-trader がデータに基づき方針を確定し、`scripts/apply_strategy_review.py` または SE 経由で反映する。承認待ちで止めない。

## 定期サイクル

| 頻度 | 内容 |
|------|------|
| 毎週 | `analytics:tuning` 確認。exits 増加時のみ深掘り |
| 2週間 | 銘柄×戦略 SQL、verify:signals |
| 月次 | 銘柄リスト見直し、リスク設定レビュー |

データ蓄積が `exits < 3` の銘柄/戦略は **変更しない**（`keep_watch`）。

## 関連ファイル

| 用途 | パス |
|------|------|
| 集計 | `app/services/trade_analytics_service.py` |
| CLI | `scripts/analyze_tuning_data.py` |
| Task | `Taskfile.yml` → `analytics:tuning`, `verify:signals`, `adjust:filters` |
| 運用 | `.docs/operations.md` |
