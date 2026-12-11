#!/usr/bin/env bash
# 薄包装：真正逻辑在 gateway/agent_cli.py（跨平台）。
set -uo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PY="$ROOT/gateway/.venv/bin/python"
[ -x "$PY" ] || PY="$ROOT/gateway/.venv/Scripts/python.exe"
if [ ! -x "$PY" ]; then
  if command -v python3 >/dev/null 2>&1; then PY=python3; else PY=python; fi
fi
exec "$PY" "$ROOT/gateway/agent_cli.py" doctor "$@"
