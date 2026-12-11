#!/usr/bin/env bash
# 薄包装：真正逻辑在 gateway/agent_cli.py（跨平台）。
set -uo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PY="$ROOT/gateway/.venv/bin/python"
[ -x "$PY" ] || PY=python3
exec "$PY" "$ROOT/gateway/agent_cli.py" status "$@"
