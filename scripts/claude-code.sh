#!/usr/bin/env bash
set -euo pipefail

PROJECT_DIR="${PWD}"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ENV_FILE="${SCRIPT_DIR}/../.claude-proxy.env"

if [[ ! -f "${ENV_FILE}" ]]; then
  echo "Missing ${ENV_FILE}" >&2
  echo "Create it from .claude-proxy.env.example in the same folder." >&2
  exit 1
fi

set -a
source "${ENV_FILE}"
set +a

if [[ -z "${PROXY_BEARER_TOKEN:-}" ]]; then
  echo "PROXY_BEARER_TOKEN is required in ${ENV_FILE}" >&2
  exit 1
fi

CLAUDE_BASE_URL="${CLAUDE_BASE_URL:-http://localhost:18000}"
CLAUDE_MODEL_ALIAS="${CLAUDE_MODEL_ALIAS:-opus}"

if ! curl -fsS "${CLAUDE_BASE_URL}/healthz" >/dev/null 2>&1; then
  echo "Proxy is not healthy at ${CLAUDE_BASE_URL}" >&2
  echo "Start proxy repo first: task proxy:up" >&2
  exit 1
fi

cd "${PROJECT_DIR}"
exec env \
  ANTHROPIC_BASE_URL="${CLAUDE_BASE_URL}" \
  ANTHROPIC_API_KEY="${PROXY_BEARER_TOKEN}" \
  ANTHROPIC_MODEL="${CLAUDE_MODEL_ALIAS}" \
  claude "$@"
