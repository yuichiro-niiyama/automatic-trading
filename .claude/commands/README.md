# Project Claude Commands

このディレクトリは、Claude Code で使う project custom commands です。

利用例:
- `/project:cost-plan`
- `/project:safe-implement`
- `/project:targeted-review`
- `/project:minimal-verify`
- `/project:ship-note`

目的:
- 品質を維持しながらトークン消費を抑える
- セキュリティ制約を常時適用する
- 報告を短く標準化する

## 常時参照ルール

- 詳細ポリシーは `.claude/CLAUDE.md` を正とする。
- command は `CLAUDE.md` の実行補助として使う。

## 実装前チェック（短縮版）

- `.docs/roadmap.md` で対象フェーズと依存関係を確認したか
- 対象外フェーズへ拡張していないか
- 仕様不足時に `.docs/requirements.md` / `.docs/api-spec.md` / `.docs/architecture.md` を確認したか
- 機密情報（`.env` など）を読まない前提になっているか

## 実装後チェック（短縮版）

- docstring / コメント / Swagger `description` `example` を必要箇所へ反映したか
- 仕様変更に合わせて `.docs` と `.env.example` を更新したか
- 最小テスト + 影響範囲テストを実行したか
- `.docs/roadmap.md` の進捗チェックを更新したか
- 報告を「何を変えたか / なぜ必要か / 検証結果」で短くまとめたか
