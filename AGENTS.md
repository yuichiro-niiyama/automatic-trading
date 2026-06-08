# Agent チーム（automatic-trading）

## デフォルト動作

**実装・修正・取引ロジック・検証の依頼では、ユーザーが言わなくても最初に `team-manager` がタスクボードを出し、下記 Agent へ委譲する。**

## 手順の正（`.cursor/agents/` / `.claude/agents/`）

| ロール | モデル | いつ |
|--------|--------|------|
| `team-manager` | 親 | **常に最初** |
| `us-day-trader` | haiku | 売買アルゴ・パラメータ・リスク |
| `system-engineer` | 状況に応じて | コード実装 |
| `team-tester` | haiku | 検証（API 含む） |
| `db-reviewer` | sonnet | DB 変更（Claude のみ） |

**Owner** = あなた（本番・大きなパラ変更の承認）

## フロー

Manager → Trader（取引時）→ Owner → SE → Tester → `targeted-review` → `ship-note`

## 横断 Skill

**SE が読む**: `coding-standard`, `safe-implement`, `cost-plan`, `minimal-verify`, `targeted-review`, `ship-note`

**定期評価（Manager → us-day-trader）**: `strategy-review`

## セキュリティ

`.env` / API キー禁止
