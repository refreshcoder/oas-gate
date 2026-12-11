#!/usr/bin/env bash
# 单容器入口：gateway 作为 OAS 的 supervisor。
# OAS server 不再由 entrypoint 启动，而是由 gateway 的 OasSupervisor 拉起，
# 这样面板里的「重启/更新 OAS」才能真正控制它。
set -euo pipefail

export OAS_ROOT="${OAS_ROOT:-/app/OnmyojiAutoScript}"
export OAS_EVENT_ROOT="${OAS_EVENT_ROOT:-$OAS_ROOT/log/events}"
export OAS_SERVER_URL="${OAS_SERVER_URL:-http://127.0.0.1:22267}"
export OAS_WEB_HOST="${OAS_WEB_HOST:-127.0.0.1}"
export OAS_WEB_PORT="${OAS_WEB_PORT:-22267}"
export OAS_ACCOUNTS="${OAS_ACCOUNTS:-LEVEL MAVEL}"
export OAS_SUPERVISED=1
export OAS_PYTHON="${OAS_PYTHON:-/usr/local/bin/python3}"
export OAS_TAP_DIR="${OAS_TAP_DIR:-/opt/oas-tap}"
mkdir -p "$OAS_EVENT_ROOT" "$OAS_ROOT/log"

echo "[entrypoint] supervised mode: OAS_ROOT=$OAS_ROOT python=$OAS_PYTHON accounts='$OAS_ACCOUNTS'"

cd /opt/oas-gate/gateway
exec /opt/oas-gate/gateway/.venv/bin/python -m uvicorn main:app \
  --host 0.0.0.0 --port 8765 --proxy-headers
