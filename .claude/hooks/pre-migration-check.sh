#!/bin/bash
# PreToolUse hook — alembic/versions/ 以下のファイル編集時に警告
f=$(jq -r '.tool_input.file_path // empty' 2>/dev/null)
case "$f" in
  *alembic/versions/*)
    cat << 'EOF'
{
  "hookSpecificOutput": {
    "hookEventName": "PreToolUse",
    "additionalContext": "[HOOK] 警告: alembic/versions/ 以下のマイグレーションファイルを編集しようとしています。適用済みマイグレーションの編集はデータ損失のリスクがあります。新規マイグレーションの作成の方が安全です。それでも編集しますか？"
  }
}
EOF
    ;;
esac
