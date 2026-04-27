# システム構成

```mermaid
graph TD
A[Client / Admin UI] --> B[FastAPI]
B --> C[Trade Engine]
B --> D[Strategy Engine]
B --> E[Risk Manager]
B --> F[Scheduler]
B --> G[(PostgreSQL)]
C --> H[moomoo OpenAPI]
B --> I[Discord / Slack通知]
```

## レイヤ構成

- api: RESTエンドポイント
- services: 業務ロジック
- repositories: DBアクセス
- models: ORMモデル
- schemas: Pydantic DTO
- strategies: 売買戦略
- workers: 定期実行処理

## API設計ルール

- すべてのHTTPエンドポイントは `domain/api/**` 配下に統一する
- API確認は Swagger UI（`domain/api/docs`）を利用する
