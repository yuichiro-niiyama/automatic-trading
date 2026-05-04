#!/bin/bash
# PreToolUse hook — Pythonファイル編集時に coding-standard skill 参照をリマインド
f=$(jq -r '.tool_input.file_path // empty' 2>/dev/null)
case "$f" in
  *.py)
    cat << 'EOF'
{
  "hookSpecificOutput": {
    "hookEventName": "PreToolUse",
    "additionalContext": "[HOOK] Pythonファイル編集前: coding-standard スキルを参照しているか確認せよ。未読なら先に Skill ツールで coding-standard を読み込め。"
  }
}
EOF
    ;;
esac
