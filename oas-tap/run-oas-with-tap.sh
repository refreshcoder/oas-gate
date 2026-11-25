#!/usr/bin/env bash
# 用 oas-tap 启动 OAS（零侵入：不改 OAS 任何文件）
#
# 用法：
#   ./run-oas-with-tap.sh                          # 在 OAS 仓库根目录执行
#   ./run-oas-with-tap.sh --run datengu            # 透传给 OAS server.py
#   OAS_ACCOUNT=xiaoB ./run-oas-with-tap.sh                        # 指定账号
#   OAS_TAP=0 ./run-oas-with-tap.sh                                # 临时关闭埋点
#
# 原理：把 oas-tap/ 放进 PYTHONPATH，sitecustomize.py 会在解释器启动时
# 自动加载并 patch logging.Logger._log。OAS 源码零改动，删掉本目录即完全回退。
set -euo pipefail

TAP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
: "${OAS_EVENT_ROOT:=./log/events}"

export PYTHONPATH="${TAP_DIR}${PYTHONPATH:+:$PYTHONPATH}"
export OAS_TAP="${OAS_TAP:-1}"
export OAS_EVENT_ROOT

echo "[oas-tap] PYTHONPATH += $TAP_DIR"
echo "[oas-tap] events -> $OAS_EVENT_ROOT"
echo "[oas-tap] 启动 OAS（gateway 请用 OAS_EVENT_ROOT=$OAS_EVENT_ROOT 启动）"

exec python server.py "$@"
