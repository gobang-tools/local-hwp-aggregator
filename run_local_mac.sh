#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "$0")" && pwd)"
PY="${HWP_AGG_PYTHON:-$(command -v python3)}"
cd "$ROOT"
PORT="${HWP_AGG_PORT:-8040}"
echo "한글 양식 통일·부서 취합기 시작: http://127.0.0.1:${PORT}"
(sleep 1 && open "http://127.0.0.1:${PORT}" >/dev/null 2>&1 || true) &
exec "$PY" -m hwp_aggregator.server
