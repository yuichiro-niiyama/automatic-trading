# CLAUDE 実行ポリシー

## 最重要

- **実装前は必ず Skill ツールで `cost-plan` → `safe-implement` → `coding-standard` の順に読み込め。**
- **検証時は `minimal-verify`、完了時は `targeted-review` → `ship-note` を読み込め。**
- 進行基準は `.docs/roadmap.md` と `.docs/requirements.md` を正とする。
- API パスは `/api/**` を維持する。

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
