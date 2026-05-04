---
description: マルチエージェントチームで実装する。PM/SE/Tester/株専門家をサブエージェントとして起動。
---

# Team Development

実装タスクをチーム体制で進める。各ロールをサブエージェントとして起動し、品質と速度を両立する。

## チーム起動

実装タスクを受けたら、以下の順でエージェントを起動する:

### 1. Planner（PM 兼 設計）
```
Agent(description="実装計画の立案", subagent_type="Plan", prompt="...")
```
- `.docs/roadmap.md` の対象フェーズ・依存関係を確認
- スコープを明確化し、対象外への拡張を防止
- 仕様不足があれば `.docs/requirements.md` / `.docs/api-spec.md` を確認
- 実装計画を3行以内の Scope / Edit Plan / Verify Plan / Risks で出力

### 2. Stock Expert（株の専門家）— 必要な場合のみ
```
Agent(description="株取引ロジックのレビュー", subagent_type="general-purpose", prompt="...")
```
- 取引ルール・銘柄選定・リスク条件の妥当性をレビュー
- マーケットイベントの扱いを確認

### 3. System Engineer（実装者）
```
Agent(description="安全な実装の実行", subagent_type="general-purpose", prompt="...")
```
- `coding-standard` スキルを参照
- 最小差分で実装
- セキュリティルールを厳守（`.env` 等を読まない）
- docstring, Schema Field の description/examples を付与
- Alembic migration 命名: `YYYYMMDD_NN_説明.py`

### 4. Tester（検証者）— 実装完了後に起動
```
Agent(description="テスト実行と検証", subagent_type="general-purpose", prompt="...")
```
- `minimal-verify` スキルを参照
- 最小の検証コマンドから開始し、失敗時のみ拡大
- 全体テストは最後

## レビュー・報告

全エージェント完了後、`targeted-review` → `ship-note` の順に仕上げる。
