#!/usr/bin/env bash
# 一键初始化开发环境。
#
# 设计原则：
#   - OAS 本体与 gateway **绝不共享 Python 环境**（依赖冲突：fastapi/pydantic/starlette 版本全不同）
#   - gateway 用宿主 Python（3.11+），OAS 用 Docker 内的 Python 3.10
#   - 两者只通过「NDJSON 文件 + HTTP」通信，不 import 彼此的包
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

echo "==> 1/4 同步 OAS submodule（锁定 commit）"
git submodule update --init --recursive

# 让 submodule 忽略「运行时必然被改写」的文件（config/template.json）。
# skip-worktree 是**本地索引标志**，新克隆不会自带，所以必须在这里执行一次。
"$ROOT/scripts/oas-submodule-ignore.sh" apply

echo "==> 2/4 安装 gateway 依赖（宿主 Python）"
if [ ! -d gateway/.venv ]; then
  python3 -m venv gateway/.venv
fi
gateway/.venv/bin/pip install -q --upgrade pip
gateway/.venv/bin/pip install -q -r gateway/requirements.txt

echo "==> 3/4 安装前端依赖"
if command -v pnpm >/dev/null 2>&1; then
  (cd web && pnpm install --silent)
else
  (cd web && npm ci --silent 2>/dev/null || npm install --silent)
fi

echo "==> 4/4 检查 OAS 运行时（Docker）"
if command -v docker >/dev/null 2>&1; then
  echo "    docker 可用。构建 OAS 镜像："
  echo "      ./scripts/oas-docker.sh build"
else
  echo "    ⚠ 未检测到 docker。OAS 本体需要 Python 3.10，"
  echo "      要真正运行请先装 Docker（见 vendor/oas/deploy/docker/Dockerfile）。"
  echo "      仅做前端/gateway 开发可以忽略。"
fi

echo
echo "完成。启动："
echo "  ./scripts/dev.sh          # gateway(:8765) + web(:3999)"
echo "  ./scripts/oas-docker.sh run datengu   # 在容器里跑 OAS 并开启 tap"
