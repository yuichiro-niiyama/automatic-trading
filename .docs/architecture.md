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
```

## 主要コンポーネント

| コンポーネント | ファイル | 役割 |
|---|---|---|
| BrokerService | services/broker_service.py | moomoo/OpenD 接続、口座、注文、約定、ポジション同期 |
| SignalService | services/signal_service.py | 6戦略（RSI/MACD/Squeeze Breakout/EMA Pullback/VWAP Reversion/ORB）の一次判定＋共通フィルタ＋同銘柄の信頼度スコア集約。SecondaryJudge で AI 二次判定差し替え可。共通フィルタ（volume_multiplier/max_atr_pct/trend_window）は戦略パラメータで上書き可 |
| PaperTradingService | services/paper_trading_service.py | 模擬注文発行→バリデーション→約定シミュレーション。idempotency_key による重複発注防止 |
| RiskService | services/risk_service.py | 損切・利確・日次損失上限・緊急停止・ポジション数上限・資金配分。緊急停止状態は bot_settings で管理 |
| BotService | services/bot_service.py | 取引モード切替（paper/live）、Bot状態取得、設定更新 |
| PnlService | services/pnl_service.py | 損益集計（日次・銘柄別・戦略別）。moomoo 履歴注文から実現損益を算出 |
| BacktestService | services/backtest_service.py | バックテスト実行・比較 |
| AuditService | services/audit_service.py | 操作監査ログ記録 |
| NotificationService | services/notification_service.py | イベント通知（Console/Slack） |

## 稼働モード

- **paper**: 模擬取引。moomoo OpenD SIMULATE 環境経由で注文執行。
- **live**: 実売買。moomoo 経由で実際に発注。`confirmed: true` が必須。
- 取引モードは `system_settings.trading_mode` で管理。env var より優先。

## データストア

- **PostgreSQL**: メインDB（SQLAlchemy + Alembic でスキーマ管理）
- **SettingCache**: TTL 付きインメモリキャッシュ。bot_setting / system_setting / watchlist / strategy の読み取りを高速化

## ER概要

```
system_settings (1) ─── 証券会社接続・取引モード
bot_settings (1) ─── リスク設定・自動運転・緊急停止状態
watchlist_items ───< 監視銘柄マスタ（戦略セットから参照）
strategy_configs ───< 戦略マスタ（戦略セットから参照）
strategy_sets ───< strategy_set_strategies >─── strategy_configs
strategy_sets ───< strategy_set_symbols >─── watchlist_items
orders ───< 注文ライフサイクル (PENDING→FILLED/CANCELED/REJECTED)
paper_positions ───< 模擬ポジション (symbol + trading_mode で一意)
audit_logs ───< 操作監査ログ
```

## 共通フィルタ層

`SignalService._apply_common_filters` で全シグナルに適用する。パラメータは戦略の `parameters` JSONB で個別上書き可。

| フィルタ | パラメータキー | 既定値 | 説明 |
|---|---|---|---|
| 出来高 | `volume_multiplier` | 1.0 | 当日イントラデイ足の平均 × N 倍以上を要求。0 で無効化 |
| ATR% | `max_atr_pct` | 3.0 | ATR/終値 × 100 が上限以下のみ通過 |
| トレンド | `trend_window` | 50 | EMA(N) とシグナル方向の一致を確認。0 で無効化 |

出来高フィルタは `_today_intraday_candles()` で当日足のみを対象とし、市場開場直後のラッシュ高出来高が翌時間帯の判定に影響しないよう設計している。

## API設計ルール

- 全エンドポイントは `/api/**` 配下
- Swagger UI: `/api/docs`
- OpenAPI JSON: `/api/openapi.json`
