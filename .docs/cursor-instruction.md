# Cursor Agent 指示書

このリポジトリの `.docs` 配下仕様書を参照し、以下条件で初期実装してください。
必要機能の全体像は `.docs/requirements.md` を正とし、進行に応じて各ドキュメントを更新してください。

## 技術要件

- Python 3.12+
- FastAPI
- PostgreSQL
- SQLAlchemy 2.x
- Alembic
- Pydantic v2
- Docker Compose
- pytest

## 実装方針

- Clean Architecture を意識すること
- API層と業務ロジックを分離すること
- DBアクセスは repository 経由にすること
- .env で設定管理すること
- ログ出力を実装すること
- 型ヒントを徹底すること
- クラス、APIハンドラ、サービスメソッドには docstring を記載すること
- 処理の意図や注意点が読み取りにくい箇所には、簡潔なコメントを記載すること
- Swagger から実行しやすいように、Query / Body / Response には description と example を可能な限り記載すること

## 初回生成タスク

1. ディレクトリ作成
2. FastAPI 起動可能状態
3. DB接続設定
4. users / bot_settings / orders テーブル作成
5. /health 実装
6. Docker起動確認

## Phase1 スコープ明確化

- 対象は基盤構築のみ（Phase2以降の証券API連携・戦略実装は含めない）
- APIは最低限 `/api/health` を提供し、DB接続確認を含める
- Alembic で初期マイグレーションを管理する
- Compose で `api` と `db` を起動できる状態にする

## 実売買に関する注意

- live-trade は接続確認、ペーパートレード、リスク管理、テスト手順が整うまで実装対象外とする
- 注文処理は dry-run / paper-trade から実装する
- 実売買の有効化には最大損失、最大ポジション、二重発注防止、緊急停止を必須とする

## APIパス規約

- すべてのAPIエンドポイントは `/api/**` とすること
- Swagger UI は `/api/docs` で確認できるようにすること
