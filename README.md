# automatic-trading

FastAPI + PostgreSQL + SQLAlchemy + Alembic で構築する自動売買Botのバックエンドです。  
現在は Phase1（基盤構築）まで実装しています。

## 技術スタック

- Python 3.12
- FastAPI
- PostgreSQL
- SQLAlchemy 2.x
- Alembic
- Docker Compose
- pytest

## APIルール

- APIエンドポイントはすべて `domain/api/**` 配下
- Swagger UI: `domain/api/docs`
- OpenAPI JSON: `domain/api/openapi.json`

ローカルで起動した場合:

- Swagger UI: [http://localhost:8000/api/docs](http://localhost:8000/api/docs)
- Health Check: [http://localhost:8000/api/health](http://localhost:8000/api/health)

## セットアップ

1. `.env.example` をコピーして `.env` を作成
2. Docker を起動
3. コンテナ起動
4. マイグレーション実行

```bash
cp .env.example .env
task init
```

DBをGUIで確認したい場合（Adminer）:

```bash
task up
```

- Adminer: [http://localhost:5050](http://localhost:5050)

## よく使うコマンド

```bash
task up       # 起動（build含む）
task down     # 停止
task restart  # 再起動
task migrate  # alembic upgrade head
task test     # pytest
```

## Phase1 実装範囲

- FastAPI 初期構成
- PostgreSQL 接続
- SQLAlchemy + Alembic 設定
- 初期テーブル作成（`users`, `bot_settings`, `orders`）
- `/api/health` 実装

## ディレクトリ構成（抜粋）

```text
app/
  api/
  core/
  models/
  repositories/
  schemas/
  services/
alembic/
tests/
```
