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
| PaperTradingService | services/paper_trading_service.py | 模擬注文発行→バリデーション→約定シミュレーション |
| RiskService | services/risk_service.py | 損切・利確・日次損失上限・緊急停止・ポジション数上限・資金配分 |
| BotService | services/bot_service.py | 取引モード切替（paper/live）、Bot状態取得 |
| PnlService | services/pnl_service.py | 損益集計（日次・銘柄別・戦略別） |
| BacktestService | services/backtest_service.py | バックテスト実行・比較 |
| AuditService | services/audit_service.py | 操作監査ログ記録 |
| NotificationService | services/notification_service.py | イベント通知（Console/Slack） |

## 稼働モード

- **paper**: 模擬取引。内部約定シミュレーション。全注文・ポジションは内部管理。
- **live**: 実売買。moomoo 経由で実際に発注。`confirmed: true` が必須。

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
