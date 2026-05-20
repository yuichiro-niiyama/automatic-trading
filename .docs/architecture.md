# システム構成

## レイヤ構成

```
app/
  api/v1/        # REST エンドポイント（リクエスト処理のみ）
  services/      # 業務ロジック
  repositories/  # DB アクセス
  models/        # SQLAlchemy ORM モデル
  schemas/       # Pydantic リクエスト/レスポンス DTO
  core/          # 設定、DB接続、ロギング
  interfaces/    # BrokerGateway 等の抽象インターフェース
  factories/     # BrokerFactory 等の生成
  strategies/    # 戦略 evaluator（StrategyRegistry）
```

## 主要コンポーネント

| コンポーネント | ファイル | 役割 |
|---|---|---|
| BrokerGateway / BrokerService | interfaces/broker_gateway.py, services/broker_service.py | moomoo/OpenD 接続、口座、注文、約定、ポジション取得（SDK 正） |
| BrokerFactory | factories/broker_factory.py | DB 設定を反映した BrokerGateway 生成。モード切替時にキャッシュ無効化 |
| TradingProfile | services/trading_profile.py | モード依存設定（trade_env, security_firm, market, currency）の不変値オブジェクト |
| TradingService | services/trading_service.py | paper/live 共通の注文・ポジション API。`/api/trading/*` の実装 |
| SignalService | services/signal_service.py | 6戦略の一次判定＋共通フィルタ＋同銘柄の信頼度スコア集約。SecondaryJudge で AI 二次判定差し替え可 |
| StrategyRegistry | strategies/registry.py | strategy_type → evaluator の登録 |
| RiskService | services/risk_service.py | 損切・利確・日次損失上限・緊急停止・ポジション数上限・資金配分 |
| BotService | services/bot_service.py | 取引モード切替（paper/live）、Bot状態取得、設定更新 |
| PnlService | services/pnl_service.py | 損益集計（日次・銘柄別）。moomoo 履歴注文から実現損益を算出 |
| BacktestService | services/backtest_service.py | バックテスト実行・比較 |
| AuditService | services/audit_service.py | 操作監査ログ記録 |
| NotificationService | services/notification_service.py | イベント通知（Console/Slack） |

## 稼働モード

- **paper**: 模擬取引。moomoo OpenD SIMULATE 環境経由で注文執行。既定証券会社 `FUTUINC`。
- **live**: 実売買。moomoo 経由で実際に発注。`confirmed: true` が必須。既定証券会社 `FUTUJP`。
- 取引モード・証券会社・市場・通貨は `system_settings`（DB）で管理。未設定時はコード内デフォルト。
- `.env` は OpenD 接続（`MOOMOO_OPEND_HOST/PORT`）と DB 接続のみ。
- `PATCH /api/bot/mode` または `PATCH /api/system/settings` で live 化する場合、`confirmed: true` が必須。

## データストア

- **PostgreSQL**: 戦略・Bot 設定・auto_trade フラグ等のプロジェクト固有設定
- **moomoo SDK**: 注文・ポジション・約定・口座の正（リアルタイム取得）
- **SettingCache**: TTL 付きインメモリキャッシュ。bot_setting / system_setting / watchlist / strategy の読み取りを高速化

## ER概要

```
system_settings (1) ─── 証券会社接続・取引モード
bot_settings (1) ─── リスク設定・自動運転・緊急停止状態
watchlist_items ───< 監視銘柄マスタ（戦略セットから参照）
strategy_configs ───< 戦略マスタ（戦略セットから参照）
strategy_sets ───< strategy_set_strategies >─── strategy_configs
strategy_sets ───< strategy_set_symbols >─── watchlist_items
paper_positions ─── auto_trade_enabled フラグのみ (symbol + trading_mode で一意)
audit_logs ───< 操作監査ログ
```

## 共通フィルタ層

`app/strategies/filters.py` の `apply_common_filters` で全シグナルに適用する。パラメータは戦略の `parameters` JSONB で個別上書き可。

| フィルタ | パラメータキー | 既定値 | 説明 |
|---|---|---|---|
| 出来高 | `volume_multiplier` | 1.0 | 当日イントラデイ足の平均 × N 倍以上を要求。0 で無効化 |
| ATR% | `max_atr_pct` | 3.0 | ATR/終値 × 100 が上限以下のみ通過 |
| トレンド | `trend_window` | 50 | EMA(N) とシグナル方向の一致を確認。0 で無効化 |

## API設計ルール

- 全エンドポイントは `/api/**` 配下
- Swagger UI: `/api/docs`
- OpenAPI JSON: `/api/openapi.json`
- 注文・ポジション・約定: `/api/trading/*`（paper/live 共通、moomoo SDK 正）
- 接続診断・口座権限: `/api/broker/*`（trading データの重複取得は行わない）
