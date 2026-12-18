#!/usr/bin/env bash
# 单容器入口。
#
# 安全默认值：
#   OAS_SUPERVISED=0  OAS 不启动
#   RUNNER_ENABLED=0  Runner 不启动
#
# Phase 0/1 的 runner 模式：
#   OAS_SUPERVISED=0 RUNNER_ENABLED=1 RUNNER_ACTIONS_ENABLED=0
# 两个进程由同一个容器托管；动作在 Runner 内部仍默认禁用。
set -euo pipefail

export OAS_ROOT="${OAS_ROOT:-/app/OnmyojiAutoScript}"
export OAS_EVENT_ROOT="${OAS_EVENT_ROOT:-$OAS_ROOT/log/events}"
export OAS_SERVER_URL="${OAS_SERVER_URL:-http://127.0.0.1:22267}"
export OAS_WEB_HOST="${OAS_WEB_HOST:-127.0.0.1}"
export OAS_WEB_PORT="${OAS_WEB_PORT:-22267}"
export OAS_ACCOUNTS="${OAS_ACCOUNTS:-LEVEL MAVEL}"
export OAS_SUPERVISED="${OAS_SUPERVISED:-0}"
export OAS_PYTHON="${OAS_PYTHON:-/usr/local/bin/python3}"
export OAS_TAP_DIR="${OAS_TAP_DIR:-/opt/oas-tap}"
export RUNNER_ENABLED="${RUNNER_ENABLED:-0}"
export RUNNER_ACTIONS_ENABLED="${RUNNER_ACTIONS_ENABLED:-0}"
export RUNNER_SHOT_ROOT="${RUNNER_SHOT_ROOT:-/data/runner-shots}"
mkdir -p "$OAS_EVENT_ROOT" "$OAS_ROOT/log"

echo "[entrypoint] OAS_SUPERVISED=$OAS_SUPERVISED OAS_ENABLED=${OAS_ENABLED:-1} RUNNER_ENABLED=$RUNNER_ENABLED RUNNER_ACTIONS_ENABLED=$RUNNER_ACTIONS_ENABLED"

cd /opt/oas-gate/gateway
if [ "$RUNNER_ENABLED" != "1" ]; then
  exec /opt/oas-gate/gateway/.venv/bin/python -m uvicorn main:app \
    --host 0.0.0.0 --port 8765 --proxy-headers
fi

# Runner is a separate process so a screenshot/OCR/worker loop cannot block
# the gateway API. If either process exits, stop the other instead of leaving
# an unsupervised half-service running.
/opt/oas-gate/gateway/.venv/bin/python -m runner.service &
RUNNER_PID=$!
/opt/oas-gate/gateway/.venv/bin/python -m uvicorn main:app \
  --host 0.0.0.0 --port 8765 --proxy-headers &
API_PID=$!

cleanup() {
  kill -TERM "$API_PID" "$RUNNER_PID" 2>/dev/null || true
  wait "$API_PID" "$RUNNER_PID" 2>/dev/null || true
}
trap cleanup TERM INT
set +e
wait -n "$API_PID" "$RUNNER_PID"
RUNNER_EXIT=$?
set -e
cleanup
exit "$RUNNER_EXIT"
