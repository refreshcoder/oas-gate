#!/usr/bin/env bash
# 校验 OAS submodule 的 commit 是否与预期一致。
#
# 用途：
#   - CI 里防止有人误改 submodule 指针
#   - 升级 OAS 时显式更新 EXPECTED 并写进 commit message
#
# 用法：
#   ./scripts/check-oas-version.sh          # 校验
#   ./scripts/check-oas-version.sh --update # 把当前 commit 写入 EXPECTED
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

EXPECTED_FILE="scripts/oas-version.txt"

current="$(git -C vendor/oas rev-parse HEAD)"

if [ "${1:-}" = "--update" ]; then
  echo "$current" > "$EXPECTED_FILE"
  echo "已更新 $EXPECTED_FILE -> $current"
  echo "记得提交：git add $EXPECTED_FILE && git commit -m 'chore: bump OAS to ${current:0:7}'"
  exit 0
fi

if [ ! -f "$EXPECTED_FILE" ]; then
  echo "缺少 $EXPECTED_FILE，先执行：$0 --update"
  exit 1
fi

expected="$(tr -d '[:space:]' < "$EXPECTED_FILE")"

if [ "$current" != "$expected" ]; then
  cat >&2 <<EOF
✗ OAS 版本不一致
  期望: $expected
  实际: $current

如果你是有意升级 OAS：
  ./scripts/check-oas-version.sh --update
  git add scripts/oas-version.txt vendor/oas
  git commit -m "chore: bump OAS to ${current:0:7}"

如果是误操作：
  git submodule update --init vendor/oas
EOF
  exit 1
fi

echo "✓ OAS @ ${current:0:7}"
