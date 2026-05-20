# Cursor Agent 指示書

このリポジトリの `.docs` 配下仕様書を参照し、以下条件で実装・改修してください。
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
- `.env` は OpenD/DB 接続情報のみ。取引プロファイルは DB `system_settings` で管理すること
- ログ出力を実装すること
- 型ヒントを徹底すること
- クラス、APIハンドラ、サービスメソッドには docstring を記載すること
- 処理の意図や注意点が読み取りにくい箇所には、簡潔なコメントを記載すること
- Swagger から実行しやすいように、Query / Body / Response には description と example を可能な限り記載すること

## アーキテクチャ要点（現行）

- 注文・ポジション・約定: **moomoo SDK 正**（ローカル `orders` テーブルは存在しない）
- paper/live 共通 API: `/api/trading/*`（`TradingService`）
- 接続診断: `/api/broker/*`（positions/orders/executions は trading へ集約済み）
- モード依存設定: `TradingProfile`（DB `system_settings` > コードデフォルト）
- 戦略 evaluator: `app/strategies/`（`StrategyRegistry`）
- DB の `paper_positions`: `auto_trade_enabled` フラグのみ

## APIパス規約

- すべてのAPIエンドポイントは `/api/**` とすること
- Swagger UI は `/api/docs` で確認できるようにすること
- 旧 `/api/paper/*` は使用しない（`/api/trading/*` に統合済み）

## 実売買に関する注意

- live モードでは `confirmed: true` が発注・モード切替に必須
- 最大損失、最大ポジション、二重発注防止、緊急停止を必須とする
- live 口座の証券会社（例: FUTUJP）は `system_settings` で管理する
