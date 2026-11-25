#!/usr/bin/env bash
# 前端纯逻辑测试（不依赖浏览器）
set -euo pipefail
cd "$(dirname "$0")/.."
export NPM_CONFIG_CACHE="${NPM_CONFIG_CACHE:-/tmp/npmcache}"
fail=0
for f in tests/*.mjs; do
  echo "== $f"
  if npx tsx "$f" >/tmp/t.out 2>&1; then tail -1 /tmp/t.out; else cat /tmp/t.out | tail -20; fail=1; fi
done
exit $fail
