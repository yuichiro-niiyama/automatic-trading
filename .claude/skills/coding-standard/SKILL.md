---
description: コーディング規約の詳細。実装時に必ず参照する。
---

# Coding Standard

このプロジェクトのコーディング規約です。実装時は以下のルールをすべて遵守すること。

## Docstring

- クラス: 概要説明（1行）
- 関数・メソッド: `Args:` / `Returns:` / `Raises:` を状況に応じて含める
- Pydantic/SQLAlchemy モデルクラス: テーブル・レスポンスの目的を1行で記述する
- 処理意図が読み取りにくい箇所には簡潔なコメントを付ける

## Schema (Pydantic / FastAPI)

- 全 `Field` に `description` を付与する。可能な限り `examples` も付ける
- `Query`, `Body`, `Path` にも `description` を付与する
- `Field` の `default` 値は適切に設定する

## レイヤー分離

- `app/api/v1/` — リクエスト処理のみ。ビジネスロジックを直接含めない
- `app/services/` — ビジネスロジック。API 層から呼ばれる
- `app/models/` — SQLAlchemy モデル
- `app/schemas/` — Pydantic リクエスト/レスポンスモデル
- `app/repositories/` — DB アクセス
- API 層で `PassThroughJudge()` や `BrokerService()` などを直接インスタンス化しない。必ず Service 経由にする

## 命名規則

- **Alembic migration ファイル**: `YYYYMMDD_NN_説明.py`（例: `20260506_06_add_max_positions.py`）
- **Alembic revision ID**: `YYYYMMDD_NN`（例: `20260506_06`）
- 他の命名は既存コードの規約に従う

## 型ヒント

- 省略可能な型は `X | None` ではなく `Optional[X]` を使う
- 複数型のユニオン（例: `float` と `Decimal`）は `Union[float, Decimal]` を使う
- `from __future__ import annotations` を付けても上記に統一する

## テスト

- 実装後は必ずテストを追加・更新する
- テストファイル: `tests/test_*.py`、テストクラス: `Test*`、テスト関数: `test_*`
- 実行: `python3 -m pytest tests/ -q`

## 取引ループ設定キャッシュ

- `setting_cache` に **ORM を put しない**（`cycle_settings.py` のスナップショット経由のみ）
- 無効化は `invalidate_cycle_settings()` に統一
- 詳細: `.cursor/rules/trading-loop-settings-cache.mdc`

## ドキュメント更新

- API 追加・変更時は `.docs/api-spec.md` を同時更新
- フェーズ完了時は `.docs/roadmap.md` のチェックボックスを更新
- 新しい環境変数は `.env.example` にのみ記載（`.env` には書かない）

## フロントエンド

- 場所: `../automatic-trading-frontend`（本プロジェクトの兄弟ディレクトリ）
- API 変更がフロントエンドに影響する場合は、フロントエンド側も確認・修正する
