---
description: "安全に最小差分で実装する"
allowed-tools: ["Read", "Glob", "Grep", "Edit", "MultiEdit", "Write", "Bash"]
---

# Secure Minimal Implementation

要求を実装してください。次の制約を必ず守ってください。

- `.env`, `.env.*`, `.claude-proxy.env`, 鍵ファイルを読まない。
- 秘密値を出力しない。必要なら `***REDACTED***` で表現する。
- 関係ファイルだけを読み、不要な全体探索をしない。
- 変更は最小差分で行う。
- 検証は最小の実行から始める。

完了時の報告は次の 3 点のみ:
1. 何を変えたか
2. なぜ必要か
3. どの検証をしたか
