#!/usr/bin/env bash
# 本地开发：同时起 gateway(:8765) 与前端 dev server(:3999)。
#
# 边界说明：
#   - gateway 跑在宿主 Python，只管「读 NDJSON + 发命令」
#   - OAS 本体（Python 3.10）不在宿主跑，用 ./scripts/oas-docker.sh 起容器
#   - 两者只通过文件与 HTTP 通信
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

if [ ! -x gateway/.venv/bin/python ]; then
  echo "✗ gateway/.venv 不存在，先跑 ./scripts/bootstrap.sh" >&2
  exit 1
fi

# OAS_ROOT 必须设置：schema/配置页/进程管理/截图全部依赖它。
# 之前漏了这一行，导致 dev.sh 起来后配置页 503、能力探测全空。
export OAS_ROOT="${OAS_ROOT:-$ROOT/vendor/oas}"
export OAS_EVENT_ROOT="${OAS_EVENT_ROOT:-$OAS_ROOT/log/events}"
export GATEWAY_PORT="${GATEWAY_PORT:-8765}"
export WEB_PORT="${WEB_PORT:-3999}"

mkdir -p "$(dirname "$OAS_EVENT_ROOT")"

cleanup() {
  echo
  echo "==> 停止子进程"
  [ -n "${GW_PID:-}" ] && kill "$GW_PID" 2>/dev/null || true
  [ -n "${WEB_PID:-}" ] && kill "$WEB_PID" 2>/dev/null || true
  wait 2>/dev/null || true
}
trap cleanup EXIT INT TERM

echo "==> gateway :$GATEWAY_PORT  (OAS: $OAS_ROOT)"
(
  cd gateway
  OAS_ROOT="$OAS_ROOT" OAS_EVENT_ROOT="$OAS_EVENT_ROOT" exec .venv/bin/python main.py
) &
GW_PID=$!

sleep 2

echo "==> web :$WEB_PORT"
(
  cd web
  exec npx vite dev --host 0.0.0.0 --port "$WEB_PORT" --strictPort
) &
WEB_PID=$!

echo
echo "  前端   http://localhost:$WEB_PORT/"
echo "  API    http://localhost:$GATEWAY_PORT/api/accounts"
echo "  Ctrl+C 退出"
wait
