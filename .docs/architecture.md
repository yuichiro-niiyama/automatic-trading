# システム構成

```mermaid
graph TD
A[Client / Admin UI] --> B[FastAPI]
B --> C[Trade Engine]
B --> D[Strategy Engine]
B --> E[Risk Manager]
B --> F[Scheduler]
B --> G[Market Data Service]
B --> H[Broker Adapter]
B --> I[(PostgreSQL)]
H --> J[moomoo API / OpenD]
B --> K[Discord / Slack / Email通知]
```

## レイヤ構成

- api: RESTエンドポイント
- services: 業務ロジック
- repositories: DBアクセス
- models: ORMモデル
- schemas: Pydantic DTO
- strategies: 売買戦略
- workers: 定期実行処理
- broker: moomoo/OpenD 連携
- risk: 注文前チェック、最大損失、緊急停止
- notifications: 通知連携

## 主要コンポーネント

- Broker Adapter: moomoo API / OpenD との接続、口座、注文、約定、ポジション同期を担当する
- Market Data Service: 株価、気配値、ローソク足、出来高を取得し、欠損や遅延を検知する
- Strategy Engine: マーケットデータと設定をもとに売買シグナルを生成する
- Risk Manager: 資金余力、最大損失、最大ポジション、取引回数、緊急停止を判定する
- Trade Engine: Risk Manager の承認後に発注し、注文状態を管理する
- Scheduler: 市場時間に応じた起動、停止、日次集計を実行する
- Notification Service: 注文、約定、損益、エラー、停止イベントを通知する

## 稼働モード

- dry-run: 発注せず、売買判断とログ記録のみ行う
- paper-trade: ペーパートレード環境または内部約定シミュレーションで検証する
- live-trade: 実口座で発注する。MVP 後半まで有効化しない

## API設計ルール

- すべてのHTTPエンドポイントは `domain/api/**` 配下に統一する
- API確認は Swagger UI（`domain/api/docs`）を利用する
