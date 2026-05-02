---
description: "変更差分を重点レビューする"
allowed-tools: ["Read", "Glob", "Grep", "Bash"]
---

# Targeted Code Review

現在の変更を、短時間で高密度にレビューしてください。

レビュー方針:
- 重大度順に指摘する（Critical -> High -> Medium）。
- バグ、回帰リスク、セキュリティ、テスト不足を優先する。
- 指摘は再現条件または失敗シナリオを含める。
- 問題がなければ「重大な問題なし」と明示する。

出力形式:
- Findings
- Open Questions
- Suggested Tests
