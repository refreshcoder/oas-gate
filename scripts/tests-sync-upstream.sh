#!/usr/bin/env bash
# 校验 sync-upstream.sh 的防护逻辑（不联网、不改仓库）。
set -uo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SCRIPT="$ROOT/scripts/sync-upstream.sh"
fail=0
ok(){ echo "✓ $1"; }
bad(){ echo "✗ $1"; fail=1; }

# 1. 语法
bash -n "$SCRIPT" && ok "语法正确" || bad "语法错误"

# 2. --check 不改动任何东西
before=$(git -C "$ROOT/vendor/oas" rev-parse HEAD 2>/dev/null)
"$SCRIPT" --check >/dev/null 2>&1
after=$(git -C "$ROOT/vendor/oas" rev-parse HEAD 2>/dev/null)
[ "$before" = "$after" ] && ok "--check 不改动 HEAD" || bad "--check 改动了 HEAD"

# 3. 未知参数要拒绝
"$SCRIPT" --bogus >/dev/null 2>&1 && bad "未知参数未拒绝" || ok "未知参数被拒绝"

# 4. 必须包含锚点校验（上游改日志格式时 tap 会静默失效）
grep -q "Scheduler: Start task" "$SCRIPT" && ok "校验任务开始锚点" || bad "缺任务开始锚点校验"
grep -q "Scheduler: End task" "$SCRIPT" && ok "校验任务结束锚点" || bad "缺任务结束锚点校验"
grep -q "Request human takeover" "$SCRIPT" && ok "校验接管锚点" || bad "缺接管锚点校验"
grep -q "script_process.func 签名" "$SCRIPT" && ok "校验 runner 依赖的签名" || bad "缺 func 签名校验"

# 5. master 必须只做快进（不能 merge 出本地独有提交）
grep -q -- "--ff-only" "$SCRIPT" && ok "master 使用 --ff-only" || bad "master 未强制快进"

# 6. 校验失败时不能推送
grep -q 'die "锚点校验失败' "$SCRIPT" && ok "锚点失败会中止" || bad "锚点失败未中止"

# 7. 不能直接用 `| head` 接 git（会 SIGPIPE 打成 141）
grep -q 'git log --oneline "master..$UP_HEAD" | head' "$SCRIPT" \
  && bad "仍用 git ... | head（会 SIGPIPE）" || ok "无 SIGPIPE 风险"

# 8. 切分支前要还原 template.json
grep -q "restore_template" "$SCRIPT" && ok "切分支前还原 template.json" || bad "未还原 template.json"

exit $fail
