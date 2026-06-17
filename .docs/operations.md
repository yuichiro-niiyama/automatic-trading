# 実売買運用手順

## 1. 起動前チェックリスト

紙取引から実売買への移行前に以下を確認する。

- [ ] OpenD が起動しており、接続可能である（`GET /api/broker/status`）
- [ ] 口座情報が取得できる（`GET /api/broker/account`）
- [ ] 取引権限・注文種別が確認済み（`GET /api/broker/capabilities`）
- [ ] BotSetting のリスク上限（max_daily_loss, stop_loss_pct, take_profit_pct）が設定済み
- [ ] 緊急停止が解除されている（`GET /api/bot/status` で emergency_stop_active=false）
- [ ] 十分な資金余力がある
- [ ] 監視銘柄リストが正しく設定されている
- [ ] 戦略パラメータが意図した値になっている
- [ ] live 用の証券会社・口座設定が `system_settings` に正しく入っている（`GET /api/system/settings`）
- [ ] paper 用と live 用で `security_firm` が異なる場合、live 切替後に `GET /api/broker/account` で口座が取得できること

## 2. システム設定（live 口座）

取引モード・証券会社・市場・通貨は DB の `system_settings` で管理する。管理 UI（システム設定画面）または API で更新可能。

```bash
# 現在値の確認
GET /api/system/settings

# live 用証券会社の設定例（FUTUJP / US / JPY）
PATCH /api/system/settings
{
  "security_firm": "FUTUJP",
  "market": "US",
  "currency": "JPY"
}
```

DB 未設定時のデフォルト: paper=`FUTUINC/US/USD`, live=`FUTUJP/US/JPY`。

`.env` に `MOOMOO_TRADING_ENV` 等の取引設定を置いても **参照されない**（OpenD 接続情報のみ `.env` で管理）。

## 3. モード切替手順

### paper → live への切替

```
PATCH /api/bot/mode
{
  "trading_mode": "live",
  "confirmed": true
}
```

- `confirmed: false` でリクエストすると確認待ちレスポンスが返る。
- 緊急停止中は live への切替がブロックされる。
- 切替後、すべての注文は `confirmed: true` 必須となる。

### live → paper への切替（ロールバック）

```
PATCH /api/bot/mode
{
  "trading_mode": "paper"
}
```

- live → paper は即時切り替わり、確認不要。
- 異常検知時は速やかに paper へ戻す。

## 4. 発注フロー（live モード時）

live モードでの発注は二段階確認が必要。

1. **確認リクエスト**（`confirmed: false`）
   ```
   POST /api/trading/orders
   {
     "symbol": "US.AAPL",
     "side": "BUY",
     "order_type": "MARKET",
     "qty": 10,
     "confirmed": false
   }
   ```
   レスポンス: `status: "CONFIRMATION_REQUIRED"`, `confirmation_required: true`

2. **確定リクエスト**（`confirmed: true`）
   ```
   POST /api/trading/orders
   {
     "symbol": "US.AAPL",
     "side": "BUY",
     "order_type": "MARKET",
     "qty": 10,
     "confirmed": true
   }
   ```
   レスポンス: 実際の発注結果（`FILLED` / `PENDING` / `REJECTED`）

## 5. 緊急時ロールバック手順

### 緊急停止の発動

```
POST /api/trading/emergency-stop?reason=market_crash&activate=true
```

- 全ポジションが成行決済される。
- 以降の新規注文はブロックされる。
- live モードも実質的に停止される（paper への切替は可能）。

### 緊急停止の解除

```
POST /api/trading/emergency-stop?activate=false
```

### 全ポジション手動決済

```
POST /api/trading/close-all-positions
```

## 6. デイトレプロ設定（小額資金向け）

### 概要

約$330（5万円相当）の小額資金で日次+1,000円（約2%）を目指すデイトレ設定。
高ボラ・高流動性の小型株を対象に VWAP Reversion と ORB Breakout を使用する。

### 初期セットアップ

```bash
# コンテナ内でセットアップスクリプトを実行（初回のみ）
docker compose exec api python scripts/setup_daytrade_pro.py
```

### 監視銘柄

| 銘柄 | 特徴 |
|---|---|
| SOFI | フィンテック、中ボラ |
| MARA | ビットコイン連動、高ボラ |
| NIO | 中国EV、高ボラ |
| RIOT | 仮想通貨マイニング、高ボラ |
| LCID | 電気自動車、高ボラ |
| F | フォード、大型・流動性高 |

### 有効戦略

| 戦略 | ktype | 特徴 | trend_window |
|---|---|---|---|
| VWAPリバージョン（5分足）| K_5M | VWAP±1.5σ 逆張り | 0（無効） |
| ORBブレイクアウト（5分足）| K_5M | 開場30分ORBレンジ抜け | 50 |

### フィルタ設定

```bash
# フィルタパラメータ変更時（コンテナ内で実行）
docker compose exec api python scripts/adjust_filters.py
```

`scripts/adjust_filters.py` を編集して `FILTER_SETTINGS` を変更後に実行する。

| パラメータ | 現在値 | 説明 |
|---|---|---|
| `volume_multiplier` | 0.0 | 出来高フィルタ無効（U字型出来高のため）|
| `max_atr_pct` | 3.0 | ATR% 上限（ボラ過大を除外）|
| `trend_window` | 0 or 50 | トレンドフィルタ EMA 期間（0で無効）|

### シグナル診断

シグナルが出ない・意図しない結果になる場合は診断スクリプトを実行する。

```bash
docker compose exec api python scripts/verify_signals.py
```

出力例（各銘柄ごとにシグナル段階と各フィルタの判定結果を表示）：
```
US.MARA: candles=200 BUY->BUY | vol[OK ...] | atr[OK ...] | trend[OK ...]
```

- `BUY->BUY`：一次シグナル、フィルタ後シグナルが一致 → 注文に進む
- `BUY->HOLD`：フィルタで除外 → vol/atr/trend の `NG` 項目を確認

### BotSetting（小額資金設定）

| 設定 | 値 |
|---|---|
| max_positions | 1（1銘柄集中） |
| stop_loss_pct | 1.0% |
| take_profit_pct | 2.0% |
| max_daily_loss | $7.00 |
| qty（戦略パラメータ） | 30株 |

## 7. 監視項目

- Bot 状態: `GET /api/bot/status` で trading_mode, daily_realized_pl, emergency_stop を定期確認
- 注文一覧: `GET /api/trading/orders` で未決済・約定状況を確認
- ポジション: `GET /api/trading/positions` で保有状況と含み損益を確認
- 損切・利確: `POST /api/trading/check-risk` で閾値判定を手動実行可能

## 8. トラブルシューティング

| 症状 | 確認項目 | 対処 |
|------|----------|------|
| 注文が通らない | Bot 状態、緊急停止 | GET /api/bot/status |
| 二重発注の疑い | 注文一覧 | GET /api/trading/orders |
| 想定外のポジション | ポジション一覧 | GET /api/trading/positions |
| live で資産が取得できない | システム設定、口座環境 | `GET /api/system/settings` → `security_firm` が live 口座と一致するか確認 |
| OpenD 切断 | Broker 状態 | GET /api/broker/status |
| 損失拡大 | 日次損益 | GET /api/bot/status → 緊急停止 |

## 9. CLI / scripts（Taskfile 経由）

スクリプトは **API を迂回せず Service 層を直接呼ぶ**（集計・修復の正は API と同一契約）。

| Task | スクリプト | 責務 |
|------|-----------|------|
| `task analytics:tuning` | `scripts/analyze_tuning_data.py` | チューニング集計表示（GET `/api/analytics/tuning-summary` と同内容） |
| `task analytics:repair-lots` | `scripts/analyze_tuning_data.py --repair-only` | ロット紐付け修復のみ（GET とは分離） |
| `task analytics:backfill-exit-strategy` | `scripts/backfill_exit_strategy_attribution.py` | 決済イベントの戦略名復元 |
| `task verify:signals` | `scripts/verify_signals.py` | 監視銘柄×戦略のシグナル診断 |
| `task adjust:filters` | `scripts/adjust_filters.py` | 共通フィルタ一括更新 |
| `task strategy:apply-review` | `scripts/apply_strategy_review.py` | 戦略レビュー結果を DB 反映 |

分析データの修復は **GET API では実行しない**。`task analytics:repair-lots` または上記 `--repair-only` を使う。
