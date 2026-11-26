#!/usr/bin/env bash
# 在 Docker 里运行 OAS（Python 3.10），并开启 oas-tap 零侵入埋点。
#
# 用法：
#   ./scripts/oas-docker.sh build              # 构建镜像（首次）
#   ./scripts/oas-docker.sh run datengu        # 启动账号 datengu
#   ./scripts/oas-docker.sh shell              # 进容器排查
#
# 关键点：
#   - 容器与宿主机共享 vendor/oas 目录（rw），日志自然落到宿主机
#   - oas-tap 通过 PYTHONPATH 挂进容器，不改 OAS 一行
#   - gateway 在宿主机，通过 OAS_EVENT_ROOT 读容器的 log/events
#   - 启动入口是 /opt/oas_runner.py 而非 script.py：
#     script.py 的 __main__ 写死 Script("oas1")，命令行账号名会被忽略。
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
OAS_DIR="$ROOT/vendor/oas"
TAP_DIR="$ROOT/oas-tap"
IMAGE="oas-cockpit/oas:3.10"

if ! command -v docker >/dev/null 2>&1; then
  echo "✗ 未安装 docker。OAS 需要 Python 3.10，无法直接用宿主 Python 跑。" >&2
  echo "  mac: https://docs.docker.com/desktop/   linux: apt install docker.io" >&2
  exit 1
fi

cmd="${1:-help}"

case "$cmd" in
  build)
    echo "==> 构建 $IMAGE（基于 vendor/oas/deploy/docker/Dockerfile）"
    docker build -t "$IMAGE" \
      -f "$OAS_DIR/deploy/docker/Dockerfile" "$OAS_DIR/deploy/docker/"
    ;;

  run)
    : "${2:?用法: $0 run <账号名>}"
    ACC="$2"
    # 容器以 root 运行，会在宿主 vendor/oas 留下 root 拥有的 log/ 与 __pycache__，
    # 导致本地 git / 开发报权限错。用宿主 UID/GID 运行可避免。
    UID_GID="$(id -u):$(id -g)"
    echo "==> 启动 OAS 账号 $ACC（tap 已挂载，以 $UID_GID 运行）"
    docker run --rm -it \
      --name "oas-$ACC" \
      --user "$UID_GID" \
      --network host \
      -e HOME=/tmp \
      -v "$OAS_DIR:/app/OnmyojiAutoScript:rw" \
      -v "$TAP_DIR:/opt/oas-tap:ro" \
      -v "$ROOT/gateway/engine/oas_runner.py:/opt/oas_runner.py:ro" \
      -e PYTHONPATH=/opt/oas-tap \
      -e OAS_ACCOUNT="$ACC" \
      -e OAS_TAP=1 \
      -e TZ=Asia/Shanghai \
      -w /app/OnmyojiAutoScript \
      "$IMAGE" \
      python3 /opt/oas_runner.py "$ACC"
    ;;

  shell)
    docker run --rm -it \
      --user "$(id -u):$(id -g)" \
      -e HOME=/tmp \
      --network host \
      -v "$OAS_DIR:/app/OnmyojiAutoScript:rw" \
      -v "$TAP_DIR:/opt/oas-tap:ro" \
      -e PYTHONPATH=/opt/oas-tap \
      -e TZ=Asia/Shanghai \
      -w /app/OnmyojiAutoScript \
      "$IMAGE" /bin/bash
    ;;

  *)
    sed -n '2,14p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'
    ;;
esac
