#!/usr/bin/env bash
# 统一测试入口：本地与 CI 跑同一条命令，消除「我这儿能过」。
#
# 用法：
#   ./scripts/test-all.sh              # 全跑
#   ./scripts/test-all.sh gateway      # 只跑某一组：gateway|tap|web|scripts
#
# 退出码：0 全过；非 0 表示至少一组失败（失败明细在输出里）。
set -uo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

GROUP="${1:-all}"

have() { command -v "$1" >/dev/null 2>&1; }

FAILED=()
PASSED=0

hr() { printf '\n\033[1m── %s ──\033[0m\n' "$*"; }
ok()   { printf '  \033[32m✓\033[0m %s\n' "$*"; PASSED=$((PASSED+1)); }
bad()  { printf '  \033[31m✗\033[0m %s\n' "$*"; FAILED+=("$*"); }

# ── gateway：自动发现所有 tests_*.py，各自有 __main__ ──
run_gateway() {
  hr "gateway"
  local py="$ROOT/gateway/.venv/bin/python"
  if [ ! -x "$py" ]; then
    bad "gateway/.venv 不存在（先跑 ./scripts/bootstrap.sh）"
    return
  fi

  # submodule 依赖的测试：CI 里若没检出 vendor/oas 会失败，这里给明确原因
  local needs_submodule=(tests_schema tests_runner tests_env tests_screens)
  local has_submodule=0
  [ -f "$ROOT/vendor/oas/script.py" ] && has_submodule=1

  for f in "$ROOT"/gateway/tests_*.py; do
    local name
    name="$(basename "$f" .py)"
    local skip=0
    for s in "${needs_submodule[@]}"; do
      if [ "$name" = "$s" ] && [ "$has_submodule" = "0" ]; then
        skip=1
        printf '  \033[33m-\033[0m %s（跳过：vendor/oas 未检出）\n' "$name"
      fi
    done
    [ "$skip" = "1" ] && continue

    if ( cd "$ROOT/gateway" && "$py" "$f" >/tmp/t_$name.log 2>&1 ); then
      ok "$name"
    else
      bad "$name"
      tail -15 "/tmp/t_$name.log" | sed 's/^/      /'
    fi
  done
}

# ── oas-tap：解析器测试（纯 stdlib，不依赖 OAS）──
run_tap() {
  hr "oas-tap"
  if ( cd "$ROOT/oas-tap" && python3 tests/test_parsers.py >/tmp/t_parsers.log 2>&1 ); then
    ok "test_parsers"
  else
    bad "test_parsers"
    tail -15 /tmp/t_parsers.log | sed 's/^/      /'
  fi
}

# ── web：自动发现所有 tests/*.mjs + 构建 ──
run_web() {
  hr "web"
  if [ ! -d "$ROOT/web/node_modules" ]; then
    bad "web/node_modules 不存在（先 npm ci）"
    return
  fi

  if ( cd "$ROOT/web" && ./tests/run.sh >/tmp/t_web.log 2>&1 ); then
    local n
    n="$(grep -c 'ALL PASS' /tmp/t_web.log || echo 0)"
    ok "web 逻辑测试（${n} 组）"
  else
    bad "web 逻辑测试"
    grep -E '✗' /tmp/t_web.log | sed 's/^/      /'
  fi

  # 构建失败 = 类型/语法错误，必须拦住
  if ( cd "$ROOT/web" && NPM_CONFIG_CACHE="${NPM_CONFIG_CACHE:-/tmp/npmcache}" \
       npx vite build >/tmp/t_build.log 2>&1 ); then
    ok "vite build"
  else
    bad "vite build"
    tail -15 /tmp/t_build.log | sed 's/^/      /'
  fi
}

# ── scripts：仓库自身防护脚本 ──
run_scripts() {
  hr "scripts"
  for s in tests-submodule-ignore tests-sync-upstream tests-daily-sync; do
    if [ -x "$ROOT/scripts/$s.sh" ]; then
      if "$ROOT/scripts/$s.sh" >/tmp/t_$s.log 2>&1; then
        ok "$s"
      else
        bad "$s"
        grep -E '✗' /tmp/t_$s.log | sed 's/^/      /'
      fi
    fi
  done

  # submodule 指针必须与 oas-version.txt 一致
  if [ -f "$ROOT/vendor/oas/script.py" ]; then
    if "$ROOT/scripts/check-oas-version.sh" >/tmp/t_ver.log 2>&1; then
      ok "submodule 版本一致"
    else
      bad "submodule 版本与 oas-version.txt 不符"
      tail -3 /tmp/t_ver.log | sed 's/^/      /'
    fi
  else
    printf '  \033[33m-\033[0m submodule 版本检查（跳过：vendor/oas 未检出）\n'
  fi
}

case "$GROUP" in
  gateway) run_gateway ;;
  tap)     run_tap ;;
  web)     run_web ;;
  scripts) run_scripts ;;
  all)
    run_gateway
    run_tap
    run_web
    run_scripts
    ;;
  *)
    echo "未知分组：$GROUP（可选 gateway|tap|web|scripts|all）" >&2
    exit 2
    ;;
esac

# ── 汇总 ──
echo
if [ ${#FAILED[@]} -eq 0 ]; then
  printf '\033[32m全部通过\033[0m（%d 项）\n' "$PASSED"
  exit 0
else
  printf '\033[31m%d 项失败\033[0m：\n' "${#FAILED[@]}"
  printf '  - %s\n' "${FAILED[@]}"
  exit 1
fi
