#!/usr/bin/env bash
# 单容器入口：先起 OAS server（带 tap），再起 gateway；任一退出则整体退出。
set -euo pipefail

export OAS_ROOT="${OAS_ROOT:-/app/OnmyojiAutoScript}"
export OAS_EVENT_ROOT="${OAS_EVENT_ROOT:-$OAS_ROOT/log/events}"
export OAS_SERVER_URL="${OAS_SERVER_URL:-http://127.0.0.1:22267}"
export OAS_WEB_HOST="${OAS_WEB_HOST:-127.0.0.1}"
export OAS_WEB_PORT="${OAS_WEB_PORT:-22267}"
export OAS_ACCOUNTS="${OAS_ACCOUNTS:-LEVEL MAVEL}"
export PYTHONPATH="/opt/oas-tap:${PYTHONPATH:-}"
export OAS_TAP=1
mkdir -p "$OAS_EVENT_ROOT"

echo "[entrypoint] OAS_ROOT=$OAS_ROOT accounts='$OAS_ACCOUNTS' web=$OAS_WEB_HOST:$OAS_WEB_PORT"

cd "$OAS_ROOT"
# shellcheck disable=SC2086
python server.py --host "$OAS_WEB_HOST" --port "$OAS_WEB_PORT" --run $OAS_ACCOUNTS &
OAS_PID=$!

cd /opt/oas-gate/gateway
/opt/oas-gate/gateway/.venv/bin/python -m uvicorn main:app \
  --host 0.0.0.0 --port 8765 --proxy-headers &
GW_PID=$!

cleanup() {
  trap - INT TERM
  kill -TERM "$OAS_PID" "$GW_PID" 2>/dev/null || true
  wait "$OAS_PID" "$GW_PID" 2>/dev/null || true
}
trap cleanup INT TERM

# 任何一个进程退出，整体退出（由 restart 策略拉起）
set +e
wait -n "$OAS_PID" "$GW_PID"
CODE=$?
cleanup
exit "$CODE"
