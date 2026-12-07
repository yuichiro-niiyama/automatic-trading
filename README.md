# automatic-trading

米国株のデイトレード自動売買 Bot のバックエンドです。  
FastAPI + PostgreSQL で API を提供し、moomoo / OpenD 経由でペーパートレードと実売買を扱います。

管理画面は別リポジトリ（`automatic-trading-frontend`）です。この API だけでも Swagger UI から動作確認できます。

## このリポジトリでできること

- 紙取引 / 実売買の注文・約定・ポジション管理（`/api/trading/*`。moomoo SDK を正とする）
- OpenD 接続・口座・取引権限の診断（`/api/broker/*`）
- Bot の起動停止、モード切替、損切・利確・日次損失上限
- 戦略セット（監視銘柄と戦略の切り替え）
- 取引分析の自動記録と調整案の確認

## 技術スタック

- Python 3.12（コンテナ内。ホストへのインストールは不要）
- FastAPI / SQLAlchemy 2.x / Alembic / Pydantic
- PostgreSQL 16
- Docker Compose
- [Task](https://taskfile.dev/)（`Taskfile.yml` のコマンドランナー）
- pytest

## 必要なもの

| ツール | 用途 | 目安 |
|---|---|---|
| Git | リポジトリの取得 | 2.x |
| Docker Desktop | API・PostgreSQL・Adminer の起動 | Compose v2 付き（`docker compose`） |
| Task | `task init` などの実行 | 3.x（[インストール](https://taskfile.dev/installation/)） |

macOS で Task を入れる例:

```bash
brew install go-task
```

OpenD（moomoo）は **API の起動には不要** です。売買・株価・口座取得を行うときに、ホスト側で OpenD を起動してください。

## 初回セットアップ

clone したディレクトリで、次の 1 コマンドです。

```bash
git clone https://github.com/yuichiro-niiyama/automatic-trading.git
cd automatic-trading
task init
```

`task init` が行うこと:

1. `.env` が無ければ `.env.example` をコピーする（既にある `.env` は上書きしない）
2. Docker イメージをビルドする
3. API・PostgreSQL・Adminer を起動し、ヘルスチェックが通るまで待つ
4. Alembic でマイグレーションを適用する

Docker Desktop が起動している必要があります。初回はイメージの取得で数分かかります。

### 起動できたかの確認

```bash
curl -sS http://localhost:8000/api/health
```

`status` と `database` が `ok` なら API と DB は繋がっています。

| URL | 説明 |
|---|---|
| http://localhost:8000/api/docs | Swagger UI |
| http://localhost:8000/api/health | ヘルスチェック |
| http://localhost:8000/api/redoc | ReDoc |
| http://localhost:5050 | Adminer（DB GUI） |

Adminer の接続先:

| 項目 | 値 |
|---|---|
| システム | PostgreSQL |
| サーバ | `db` |
| ユーザー / パスワード / データベース | `.env` の `POSTGRES_USER` / `POSTGRES_PASSWORD` / `POSTGRES_DB` |

未編集の場合、値は `.env.example` と同じです。Adminer のサーバ名は `localhost` ではなく **`db`** です（Compose のサービス名）。Mac 上の DB クライアントから繋ぐときは `localhost:5432` を使います。

止めるときは `task down` です。

## 環境変数

`.env` は Git に含まれません。`task init` が `.env.example` から作ります。中身は **接続情報だけ** です。取引モード・証券会社・市場・通貨・許可注文種別は DB（`system_settings`）または管理 UI で管理します。

| 変数 | 役割 |
|---|---|
| `APP_ENV` | 実行環境名（例: `local`） |
| `APP_LOG_LEVEL` | ログレベル |
| `POSTGRES_USER` / `POSTGRES_PASSWORD` / `POSTGRES_DB` | PostgreSQL の初期ユーザー・パスワード・DB 名 |
| `DATABASE_URL` | API から見た DB 接続文字列。ホスト名は Compose 上の `db` のままにする |
| `MOOMOO_OPEND_HOST` | OpenD のホスト。API を Docker で動かすときは `host.docker.internal` |
| `MOOMOO_OPEND_PORT` | OpenD のポート（標準は `11111`） |
| `CORS_ORIGINS` | ブラウザから API を呼ぶオリジン（カンマ区切り） |

Compose の外（Mac 上の Python）で API を直接起動する場合だけ、`MOOMOO_OPEND_HOST` を `127.0.0.1` にします。通常の `task init` では変更不要です。

DB 未設定時のコードデフォルト（`app/core/trading_constants.py`）:

- paper: `FUTUINC` / `US` / `USD`
- live: `FUTUJP` / `US` / `JPY`
- `allowed_order_types`: `NORMAL,MARKET`

## OpenD を使うとき

売買や口座確認には、moomoo の OpenD をホストで起動します。API コンテナからは `MOOMOO_OPEND_HOST`（初期値 `host.docker.internal`）の `MOOMOO_OPEND_PORT` へ接続します。

OpenD が止まっていても API 自体は起動します。接続確認は Swagger の `GET /api/broker/status` です。実売買の手順は `.docs/operations.md` を参照してください。

## よく使うコマンド

```bash
task up        # 起動
task down      # 停止
task restart   # 再起動
task migrate   # alembic upgrade head
task test      # pytest
task logs      # APIログ表示

# 任意（データ収集は Bot 運用で自動）
task analytics:clear           # 分析データのみリセット（新規集計の開始前に1回）
task analytics:tuning            # 調整案表示（例: DAYS=60）。API でも同内容を取得可
task verify:signals              # シグナル診断
task adjust:filters              # フィルタ一括更新
```

一覧は `task --list` です。

取引分析データは **Bot 起動中に自動記録** されます。集計は `GET /api/analytics/tuning-summary`（将来の管理 UI 用）または `task analytics:tuning` で確認できます。

## エンドポイント

全 API は `/api/**` 配下にマウントされます。

### API グループ概要

| プレフィックス | 役割 |
|---|---|
| `/api/trading/*` | paper/live 共通の注文・約定・ポジション・リスク管理（**moomoo SDK を正**） |
| `/api/broker/*` | OpenD 接続確認・口座・権限・取引能力チェック（診断専用） |
| `/api/bot/*` | Bot 状態・モード切替・リスク設定 |
| `/api/system/settings` | 証券会社・市場・通貨・許可注文種別 |
| `/api/strategy-sets/*` | 戦略セット（運用単位の切替） |

**破壊的変更**: 旧 `/api/paper/*` は `/api/trading/*` に統合済み。注文・ポジションの取得は broker API ではなく trading API を使用する。

## 設定の優先順位

| 種別 | 管理場所 | 例 |
|---|---|---|
| OpenD 接続 | `.env` | `MOOMOO_OPEND_HOST`, `MOOMOO_OPEND_PORT` |
| DB 接続 | `.env` | `DATABASE_URL` |
| 取引プロファイル | DB `system_settings` > コードデフォルト | `trading_mode`, `security_firm`, `market` |
| Bot リスク | DB `bot_settings` | `max_daily_loss`, `stop_loss_pct` |

## ディレクトリ構成

```
app/
  api/v1/        # HTTP エンドポイント
  core/          # 設定、DB接続、ロギング
  interfaces/    # BrokerGateway 等の抽象
  factories/     # BrokerFactory 等
  strategies/    # 戦略 evaluator（StrategyRegistry）
  models/        # SQLAlchemy モデル
  schemas/       # Pydantic リクエスト/レスポンス
  services/      # ビジネスロジック
  repositories/  # DB アクセス層
alembic/         # マイグレーション
tests/           # テスト
.docs/           # 設計ドキュメント・ロードマップ
.docker/         # Dockerfile と Python 依存関係
```

## 診断・設定スクリプト

コンテナ内で実行する（`docker compose exec api python scripts/<name>.py`）。

| Task / API | 用途 |
|---|---|
| （自動）Bot 運用 | シグナル・注文・損切利確を `trade_analytics_events` に記録 |
| `GET /api/analytics/tuning-summary` | 銘柄・戦略別の調整案（管理 UI 向け） |
| `task analytics:tuning` | 上記と同内容をターミナル表示（任意） |
| `task verify:signals` | 全銘柄×全戦略のシグナル＋フィルタ判定を一覧表示 |
| `task adjust:filters` | 共通フィルタ（volume_multiplier / max_atr_pct / trend_window）を一括変更 |

## うまく起動しないとき

| 症状 | 対処 |
|---|---|
| `task: command not found` | Task をインストールする（macOS は `brew install go-task`） |
| `Docker が見つかりません` / `Docker デーモンが起動していません` | Docker Desktop をインストールし、起動してから `task init` |
| `env file .env not found` | `task init` を使う（`.env` を自動作成する）。直接 Compose する場合は `cp .env.example .env` |
| ポート `8000` / `5432` / `5050` が使用中 | 既存コンテナを止めるか、占有プロセスを終了してから再実行 |
| マイグレーションで `service "api" is not running` | `task logs` で起動エラーを確認する。DB の起動待ちに失敗している場合は `task init` を再実行 |
| OpenD に繋がらない | OpenD をホストで起動し、`.env` の `MOOMOO_OPEND_HOST=host.docker.internal` とポートを確認する |
| Adminer から DB に繋がらない | サーバ名を `db` にする（`localhost` ではない） |

`task init` は何度実行しても既存の `.env` は残します。イメージの再ビルドとマイグレーションの再適用だけ行います。

## ライセンス

[MIT](LICENSE)

## ドキュメント

- `.docs/overview.md` — プロジェクト概要・現在稼働中の設定
- `.docs/roadmap.md` — 開発フェーズと進捗
- `.docs/requirements.md` — 要件定義
- `.docs/api-spec.md` — API 仕様
- `.docs/architecture.md` — アーキテクチャ・フィルタ設計
- `.docs/database.md` — DB 設計
- `.docs/operations.md` — 実売買運用手順・デイトレプロ設定
- `.claude/CLAUDE.md` — AI 実行ポリシー
