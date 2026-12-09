#!/usr/bin/env bash
# 校验 daily-sync.sh：语法、配置契约，以及三条真实路径
#   ① 上游有新提交 → 合并成功
#   ② 上游与本地补丁改同一文件 → 冲突，必须回滚且不留半成品
#   ③ 合并成功但 tap 锚点被上游改坏 → 必须回滚（这类问题最隐蔽）
#
# 完全离线：用本地 bare 仓库伪造 upstream / fork，不联网、不需要 docker、不动真实仓库。
set -uo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
fail=0
ok()  { echo "✓ $1"; }
bad() { echo "✗ $1"; fail=1; }

export GIT_AUTHOR_NAME=test GIT_AUTHOR_EMAIL=test@example.com
export GIT_COMMITTER_NAME=test GIT_COMMITTER_EMAIL=test@example.com

# /tmp 常常是 noexec，不能直接在那里执行脚本
pick_tmp() {
  local d f
  for d in "${TMPDIR:-}" "$ROOT/.." "${HOME:-}" /var/tmp; do
    [ -n "$d" ] && [ -d "$d" ] || continue
    f="$(mktemp "$d/.exec-probe.XXXXXX" 2>/dev/null)" || continue
    printf '#!/bin/sh\nexit 0\n' >"$f"
    chmod +x "$f"
    if "$f" >/dev/null 2>&1; then rm -f "$f"; printf '%s\n' "$d"; return 0; fi
    rm -f "$f"
  done
  return 1
}
BASE="$(pick_tmp)"
[ -n "$BASE" ] || { echo "✗ 找不到可执行脚本的临时目录（用 TMPDIR 指定）" >&2; exit 2; }
TMP="$(mktemp -d "$BASE/oas-sync-test.XXXXXX")"
trap 'rm -rf "$TMP"' EXIT

# 有些开发机（和 dsh 容器）没有 python3；这里只验证流程，
# 真正的解析器测试由 CI 的 tap job 负责。
if ! command -v python3 >/dev/null 2>&1; then
  mkdir -p "$TMP/bin"
  printf '#!/bin/sh\nexit 0\n' >"$TMP/bin/python3"
  chmod +x "$TMP/bin/python3"
  PATH="$TMP/bin:$PATH"
fi

# ── 静态契约 ─────────────────────────────────────────────────────
bash -n "$ROOT/scripts/daily-sync.sh" && ok "daily-sync 语法正确" || bad "daily-sync 语法错误"
bash -n "$ROOT/scripts/sync-upstream.sh" && ok "sync-upstream 语法正确" || bad "sync-upstream 语法错误"

for k in GATEWAY_URL DEPLOY_MODE OAS_CONTAINER_PREFIX GATEWAY_RESTART_CMD PUSH \
         WAIT_IDLE_SECONDS NOTIFY_URL NOTIFY_ON; do
  grep -q "^$k=" "$ROOT/scripts/daily-sync.env.example" \
    && ok "配置样例含 $k" || bad "配置样例缺 $k"
done

# 先部署+健康检查，最后才推送 —— 线上跑过的才算数
deploy_line=$(grep -n '[[:space:]]if ! deploy; then' "$ROOT/scripts/daily-sync.sh" | cut -d: -f1)
push_line=$(grep -n '^if ! push_all' "$ROOT/scripts/daily-sync.sh" | cut -d: -f1)
if [ -n "$deploy_line" ] && [ -n "$push_line" ] && [ "$deploy_line" -lt "$push_line" ]; then
  ok "推送发生在部署之后"
else
  bad "推送顺序不安全（deploy=$deploy_line push=$push_line）"
fi

grep -q 'git -C "$OAS" merge --abort' "$ROOT/scripts/daily-sync.sh" \
  && ok "冲突会中止合并" || bad "冲突未中止"
grep -q 'branch -f master' "$ROOT/scripts/daily-sync.sh" \
  && ok "失败会回滚 master（否则下次会误判「无更新」）" || bad "未回滚 master"
grep -q 'wait_idle' "$ROOT/scripts/daily-sync.sh" \
  && ok "部署前检查账号空闲" || bad "未检查空闲"

"$ROOT/scripts/daily-sync.sh" --bogus >/dev/null 2>&1 \
  && bad "未知参数未拒绝" || ok "未知参数被拒绝"

# ── 伪造一套「上游 + fork + 本仓库」────────────────────────────────
make_fixture() {
  local base="$1"
  mkdir -p "$base/up/module/server"
  git init -q --bare "$base/upstream.git"
  git init -q --bare "$base/fork.git"

  cat >"$base/up/script.py" <<'PY'
# Scheduler: Start task
# Scheduler: End task
# Request human takeover
# 保存详细错误的日志和截图到路径
PY
  echo 'def func(config: str, state_queue: multiprocessing.Queue, log_pipe_in):' \
    >"$base/up/module/server/script_process.py"
  echo base >"$base/up/BASE.txt"
  git -C "$base/up" init -q
  git -C "$base/up" add -A
  git -C "$base/up" commit -qm init
  git -C "$base/up" branch -M master
  git -C "$base/up" remote add origin "$base/upstream.git"
  git -C "$base/up" push -q origin master

  git clone -q "$base/upstream.git" "$base/forkwork"
  git -C "$base/forkwork" remote set-url origin "$base/fork.git"
  git -C "$base/forkwork" checkout -q -b local-patches
  echo local >"$base/forkwork/LOCAL.txt"
  git -C "$base/forkwork" add -A
  git -C "$base/forkwork" commit -qm "local patch"
  git -C "$base/forkwork" push -q origin master local-patches

  mkdir -p "$base/repo/scripts"
  cp "$ROOT/scripts/sync-upstream.sh" "$ROOT/scripts/check-oas-version.sh" \
     "$ROOT/scripts/daily-sync.sh" "$base/repo/scripts/"
  cp -r "$ROOT/oas-tap" "$base/repo/oas-tap"
  chmod +x "$base/repo/scripts/"*.sh

  git -C "$base/repo" init -q
  # 用普通嵌套 clone 代替 submodule：测试只关心 vendor/oas 是不是一个带分支的 git 仓库
  git clone -q "$base/fork.git" "$base/repo/vendor/oas"
  git -C "$base/repo/vendor/oas" checkout -q local-patches
  git -C "$base/repo/vendor/oas" rev-parse HEAD >"$base/repo/scripts/oas-version.txt"
  git -C "$base/repo" add -A
  git -C "$base/repo" commit -qm init
}

run_sync() {
  local base="$1"
  ( cd "$base/repo" && \
    UPSTREAM_URL="$base/upstream.git" \
    OAS_SYNC_CONFIG=/dev/null \
    DEPLOY_MODE=off PUSH=0 \
    GATEWAY_URL=http://127.0.0.1:9 \
    NOTIFY_URL= \
    LOG_FILE="$base/sync.log" \
    ./scripts/daily-sync.sh --force >"$base/out.log" 2>&1 )
}

push_upstream() {
  local base="$1"
  git -C "$base/up" add -A
  git -C "$base/up" commit -qm "$2"
  git -C "$base/up" push -q origin master
}

head_of() { git -C "$1/repo/vendor/oas" rev-parse HEAD; }

# ── ① 干净合并 ───────────────────────────────────────────────────
A="$TMP/a"; make_fixture "$A"
prev="$(head_of "$A")"
echo new >"$A/up/UPSTREAM_NEW.txt"
push_upstream "$A" "upstream: add file"
if run_sync "$A"; then ok "干净合并退出码 0"; else bad "干净合并退出码非 0（见 $A/out.log）"; fi
[ "$(head_of "$A")" != "$prev" ] && ok "HEAD 已前进" || bad "HEAD 未前进"
[ -f "$A/repo/vendor/oas/UPSTREAM_NEW.txt" ] && ok "上游文件已合入" || bad "上游文件缺失"
[ -f "$A/repo/vendor/oas/LOCAL.txt" ] && ok "本地补丁仍在" || bad "本地补丁被丢"

# 再跑一次：没有新提交时必须安静退出
# （先把两条分支推回 origin、提交 submodule 指针，模拟 PUSH=1 跑完后的状态）
git -C "$A/repo/vendor/oas" push -q origin master local-patches
git -C "$A/repo" add -A
git -C "$A/repo" commit -qm "bump submodule pointer"
if run_sync "$A"; then ok "无更新时退出码 0"; else bad "无更新时退出码非 0"; fi
grep -q "上游无更新" "$A/out.log" && ok "无更新时给出明确提示" || bad "无更新时没有提示"

# ── ② 冲突必须回滚 ───────────────────────────────────────────────
B="$TMP/b"; make_fixture "$B"
prev="$(head_of "$B")"
prev_master="$(git -C "$B/repo/vendor/oas" rev-parse master)"
echo upstream >"$B/up/LOCAL.txt"
push_upstream "$B" "upstream: touch local file"
if run_sync "$B"; then bad "冲突时不该返回 0"; else ok "冲突时返回非 0"; fi
[ "$(head_of "$B")" = "$prev" ] && ok "冲突后 HEAD 回到同步前" || bad "冲突后 HEAD 被移动"
[ -z "$(git -C "$B/repo/vendor/oas" status --porcelain)" ] && ok "冲突后工作区干净" || bad "冲突后工作区不干净"
[ "$(git -C "$B/repo/vendor/oas" rev-parse master)" = "$prev_master" ] \
  && ok "冲突后 master 也回滚（下次能重试）" || bad "master 未回滚"

# ── ③ 锚点被改坏必须回滚 ─────────────────────────────────────────
C="$TMP/c"; make_fixture "$C"
prev="$(head_of "$C")"
prev_master="$(git -C "$C/repo/vendor/oas" rev-parse master)"
sed -i '/Scheduler: Start task/d' "$C/up/script.py"
push_upstream "$C" "upstream: change log format"
if run_sync "$C"; then bad "锚点失效时不该返回 0"; else ok "锚点失效时返回非 0"; fi
[ "$(head_of "$C")" = "$prev" ] && ok "锚点失效后 HEAD 回到同步前" || bad "锚点失效后 HEAD 被移动"
[ "$(git -C "$C/repo/vendor/oas" rev-parse master)" = "$prev_master" ] \
  && ok "锚点失效后 master 回滚" || bad "锚点失效后 master 未回滚"

exit $fail
