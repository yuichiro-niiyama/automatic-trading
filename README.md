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

## 診断・設定スクリプト

コンテナ内で実行する（`docker compose exec api python scripts/<name>.py`）。

| スクリプト | 用途 |
|---|---|
| `scripts/verify_signals.py` | 全銘柄×全戦略のシグナル＋フィルタ判定を一覧表示。シグナルが出ない原因の診断に使う |
| `scripts/adjust_filters.py` | 共通フィルタパラメータ（volume_multiplier / max_atr_pct / trend_window）を一括変更する |
| `scripts/setup_daytrade_pro.py` | デイトレプロ設定（高ボラ銘柄＋VWAP/ORB戦略＋小額リスク設定）を初期化する |

## ドキュメント

- `.docs/overview.md` — プロジェクト概要・現在稼働中の設定
- `.docs/roadmap.md` — 開発フェーズと進捗
- `.docs/requirements.md` — 要件定義
- `.docs/api-spec.md` — API 仕様
- `.docs/architecture.md` — アーキテクチャ・フィルタ設計
- `.docs/operations.md` — 実売買運用手順・デイトレプロ設定
- `.claude/CLAUDE.md` — AI 実行ポリシー
