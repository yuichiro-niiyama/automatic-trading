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
cp .env.example .env          # OpenD 接続情報・DB 接続情報を設定
task init                     # ビルド + 起動 + マイグレーション
```

`.env` には **接続情報のみ** を置く。取引モード・証券会社・市場・通貨・許可注文種別は **DB（`system_settings`）または管理 UI** で管理する。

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

取引分析データは **Bot 起動中に自動記録** されます。集計は `GET /api/analytics/tuning-summary`（将来の管理 UI 用）または `task analytics:tuning` で確認できます。

## エンドポイント

| URL | 説明 |
|---|---|
| http://localhost:8000/api/docs | Swagger UI |
| http://localhost:8000/api/health | ヘルスチェック |
| http://localhost:5050 | Adminer（DB GUI） |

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

DB 未設定時のコードデフォルト（`app/core/trading_constants.py`）:

- paper: `FUTUINC` / `US` / `USD`
- live: `FUTUJP` / `US` / `JPY`
- `allowed_order_types`: `NORMAL,MARKET`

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

## ドキュメント

- `.docs/overview.md` — プロジェクト概要・現在稼働中の設定
- `.docs/roadmap.md` — 開発フェーズと進捗
- `.docs/requirements.md` — 要件定義
- `.docs/api-spec.md` — API 仕様
- `.docs/architecture.md` — アーキテクチャ・フィルタ設計
- `.docs/database.md` — DB 設計
- `.docs/operations.md` — 実売買運用手順・デイトレプロ設定
- `.claude/CLAUDE.md` — AI 実行ポリシー
