#!/usr/bin/env bash
# 生产模式：只起 gateway(:8765)。前端 dev server 由 vite 单独跑在 :3999。
#
# OAS_SERVER_URL 必须是容器在内部桥 yys-gate 上的地址：macvlan 地址
# （192.168.1.205）宿主机 ping 不通，走不了 HTTP。桥地址可随时查：
#   docker inspect oas --format '{{(index .NetworkSettings.Networks "yys-gate").IPAddress}}'
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."
export OAS_ROOT="${OAS_ROOT:-/mnt/user/appdata/yys-unraid-redroid/OnmyojiAutoScript}"
export OAS_EVENT_ROOT="${OAS_EVENT_ROOT:-$OAS_ROOT/log/events}"
export OAS_SERVER_URL="${OAS_SERVER_URL:-http://172.31.99.2:22267}"
cd gateway
PY=".venv/bin/python"
[ -x "$PY" ] || PY=".venv/Scripts/python.exe"
exec "$PY" -c "import uvicorn; uvicorn.run('main:app', host='0.0.0.0', port=8765, reload=False)"
