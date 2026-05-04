# automatic-trading

FastAPI + PostgreSQL + SQLAlchemy + Alembic で構築する自動売買 Bot のバックエンドです。  
moomoo/OpenD と連携し、米国株のペーパートレードおよび実売買をサポートします。

フロントエンド: [automatic-trading-frontend](../automatic-trading-frontend)

## 技術スタック

- Python 3.12+
- FastAPI / SQLAlchemy 2.x / Alembic / Pydantic
- PostgreSQL 16
- Docker Compose
- pytest

## セットアップ

```bash
cp .env.example .env          # .env を作成し、OpenD のホスト・ポート等を設定
task init                     # ビルド + 起動 + マイグレーション
```

## よく使うコマンド

```bash
task up        # 起動
task down      # 停止
task restart   # 再起動
task migrate   # alembic upgrade head
task test      # pytest
task logs      # APIログ表示
```

## エンドポイント

| URL | 説明 |
|---|---|
| http://localhost:8000/api/docs | Swagger UI |
| http://localhost:8000/api/health | ヘルスチェック |
| http://localhost:5050 | Adminer（DB GUI） |

全 API は `/api/**` 配下にマウントされます。

## ディレクトリ構成

```
app/
  api/v1/        # HTTP エンドポイント
  core/          # 設定、DB接続、ロギング
  models/        # SQLAlchemy モデル
  schemas/       # Pydantic リクエスト/レスポンス
  services/      # ビジネスロジック
  repositories/  # DB アクセス層
alembic/         # マイグレーション
tests/           # テスト
.docs/           # 設計ドキュメント・ロードマップ
```

## ドキュメント

- `.docs/roadmap.md` — 開発フェーズと進捗
- `.docs/requirements.md` — 要件定義
- `.docs/api-spec.md` — API 仕様
- `.docs/architecture.md` — アーキテクチャ
- `.claude/CLAUDE.md` — AI 実行ポリシー
