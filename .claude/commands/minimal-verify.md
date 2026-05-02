---
description: "最小コストで検証を実行する"
allowed-tools: ["Read", "Glob", "Grep", "Bash"]
---

# Minimal Verification Runner

変更に対して、最小コストで妥当性確認を実施してください。

実行ルール:
1. まず最小単位の検証コマンドを提案し実行する。
2. 失敗時のみ、次に広い検証へ進む。
3. 全体テストや重い lint は最後に回す。
4. 成功/失敗に関わらず、結果を短く要約する。

出力形式:
- Command
- Result
- Next Step
