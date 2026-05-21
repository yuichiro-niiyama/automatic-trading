# CLAUDE 実行ポリシー

## 最重要

- **実装・修正・取引ロジック・検証・調査の依頼では、最初の応答から `team-manager` としてタスクボードを出し、`.claude/agents/` のサブエージェントへ委譲する。**
- **フロー**: team-manager → us-day-trader（取引時）→ Owner 承認 → system-engineer → team-tester → `targeted-review` → `ship-note`
- **Trader・Tester は Haiku 優先。SE は `cost-plan` → `safe-implement` → `coding-standard`。**
- 進行基準は `.docs/roadmap.md` と `.docs/requirements.md` を正とする。
- API パスは `/api/**` を維持する。

## チーム（手順の正: `.claude/agents/*.md`）

| Agent             | いつ                                                     |
| ----------------- | -------------------------------------------------------- |
| `team-manager`    | **常に最初**（タスク分解・振り分け。自分では実装しない） |
| `us-day-trader`   | 売買アルゴ・パラメータ・リスク変更                       |
| `system-engineer` | コード実装                                               |
| `team-tester`     | 検証（API 含む）                                         |
| `db-reviewer`     | DB スキーマ・マイグレーション変更                        |

## セキュリティ（厳守）

読み取り・出力・要約禁止: `.env`, `.env.*`, 秘密鍵, APIキー, 接続文字列
環境変数追加は `.env.example` のみ。実値は `***REDACTED***`。

## 現在フェーズ

- Phase1-5: 完了
- Phase6: 高度化（6.1-6.3, 6.5 完了。6.4 クラウド運用は未着手）
- 取引 API: `/api/trading/*`（paper/live 共通）。broker は診断専用。
- 設定: DB `system_settings` > コードデフォルト。`.env` は OpenD/DB 接続のみ。

## Git

- ユーザーが要求したときだけコミット。メッセージは日本語。
