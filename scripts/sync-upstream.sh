#!/usr/bin/env bash
# 把 OAS submodule 同步到上游 nearaura，并把定制分支 rebase/merge 到新 master 上。
#
# 结构（见 docs/DEPLOY.md）：
#
#   upstream(nearaura)/master ──▶ refreshcoder/master   （纯净镜像，只快进）
#                                        │
#                                        └──▶ local-patches（自维护定制）
#
# 为什么 master 只做快进：它必须永远是上游的精确副本，这样
#   - 上游更新零冲突（--ff-only 必成功）
#   - git diff master local-patches 能精确展示"我改了什么"
#   - 随时可以丢弃定制、退回纯净上游
#
# 用法：
#   ./scripts/sync-upstream.sh              # 同步 master + 把 master 合进 local-patches
#   ./scripts/sync-upstream.sh --check      # 只检查有没有更新，不改任何东西
#   ./scripts/sync-upstream.sh --push       # 同步并推送两个分支
#
# **任何一步失败都会立即停止**，不会推送半成品状态。
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
OAS="$ROOT/vendor/oas"
UPSTREAM_URL="${UPSTREAM_URL:-https://github.com/nearaura/OnmyojiAutoScript.git}"
UPSTREAM_BRANCH="${UPSTREAM_BRANCH:-master}"   # 发布轨；dev 是开发轨，master 是它的合并快照
CUSTOM_BRANCH="local-patches"

CHECK_ONLY=0
DO_PUSH=0
for arg in "$@"; do
  case "$arg" in
    --check) CHECK_ONLY=1 ;;
    --push)  DO_PUSH=1 ;;
    *) echo "未知参数：$arg" >&2; exit 2 ;;
  esac
done

say() { printf '\n\033[1m==> %s\033[0m\n' "$*"; }
die() { printf '\n\033[31m✗ %s\033[0m\n' "$*" >&2; exit 1; }

[ -d "$OAS/.git" ] || [ -f "$OAS/.git" ] || die "vendor/oas 不是 git 仓库，先 git submodule update --init"

# ── 0. 工作区必须干净，否则一切操作都不安全 ──
cd "$OAS"

# config/template.json 是 OAS 运行时必然改写的（config_name 会变成账号名），
# 平时用 skip-worktree 屏蔽。但切换分支前必须真的把它还原，
# 否则 checkout 会因「本地改动会被覆盖」而中止。
restore_template() {
  git update-index --no-skip-worktree config/template.json 2>/dev/null || true
  git checkout -- config/template.json 2>/dev/null || true
  git update-index --skip-worktree config/template.json 2>/dev/null || true
}
restore_template

DIRTY="$(git status --porcelain | grep -v 'config/template.json' || true)"
if [ -n "$DIRTY" ]; then
  echo "$DIRTY" >&2
  die "submodule 工作区不干净，先提交或清理"
fi

ORIG_BRANCH="$(git branch --show-current)"
restore_branch() { git checkout -q "$ORIG_BRANCH" 2>/dev/null || true; }
trap restore_branch EXIT

# ── 1. 确保 upstream 远程存在 ──
git remote get-url upstream >/dev/null 2>&1 || {
  say "添加 upstream 远程"
  git remote add upstream "$UPSTREAM_URL"
}

# ── 2. 拉取上游 ──
say "拉取上游 $UPSTREAM_BRANCH"
git fetch upstream "$UPSTREAM_BRANCH" --quiet

UP_HEAD="$(git rev-parse "upstream/$UPSTREAM_BRANCH")"
BEHIND="$(git rev-list --count "master..$UP_HEAD")"

# 上游没新提交，不代表本地定制分支已经包含 master：
# 上次合并可能中途失败/被 abort，master 已快进而 local-patches 没跟上。
PENDING_MERGE=0
git merge-base --is-ancestor master "$CUSTOM_BRANCH" 2>/dev/null || PENDING_MERGE=1

if [ "$BEHIND" = "0" ]; then
  say "master 已是最新（$UP_HEAD 之前无新提交）"
  [ "$PENDING_MERGE" = "1" ] \
    && say "$CUSTOM_BRANCH 尚未包含 master —— 上次合并可能没完成，本次重试"
else
  say "上游有新提交：$BEHIND 个"
  # 不用 `| head`：它会让 git 收到 SIGPIPE，在 set -e 下把脚本打成 141
  git log --oneline -10 "master..$UP_HEAD" | sed 's/^/    /'
fi

if [ "$CHECK_ONLY" = "1" ]; then
  echo
  echo "检查完毕（--check 不做任何改动）"
  exit 0
fi

[ "$BEHIND" = "0" ] && [ "$PENDING_MERGE" = "0" ] && { say "无需同步"; exit 0; }

# ── 3. master 快进（必须成功，失败即中止）──
say "master 快进到 upstream/$UPSTREAM_BRANCH"
git checkout -q master
if ! git merge --ff-only "$UP_HEAD" --quiet; then
  git checkout -q "$ORIG_BRANCH"
  die "master 无法快进 —— 说明 master 上有本地独有提交，
     这违反了「master 永远等于上游」的原则。先处理掉这些提交。"
fi

# ── 4. 把新 master 合进定制分支 ──
say "把 master 合进 $CUSTOM_BRANCH"
git checkout -q "$CUSTOM_BRANCH"

if git merge-base --is-ancestor master HEAD; then
  say "$CUSTOM_BRANCH 已包含最新 master，无需合并"
else
  if ! git merge --no-edit master >/tmp/merge.log 2>&1; then
    CONFLICTS="$(git diff --name-only --diff-filter=U)"
    if [ -z "$CONFLICTS" ]; then
      # 没有冲突文件 = 合并根本没开始（多半是 git 身份缺失、权限、仓库状态异常）
      echo
      tail -20 /tmp/merge.log | sed 's/^/    /'
      die "合并失败（不是冲突，见上面的 git 输出），已停在 $CUSTOM_BRANCH 上"
    fi
    echo
    echo "合并冲突的文件："
    printf '%s\n' "$CONFLICTS" | sed 's/^/    /'
    echo
    echo "处理建议："
    echo "  - 双方各修了同一问题（ipatch vs 上游）→ 两个都保留"
    echo "  - 处理完：git add -A && git commit"
    echo "  - 放弃本次同步：git merge --abort"
    die "合并冲突，已停在 $CUSTOM_BRANCH 上，需人工处理"
  fi
fi

# ── 5. 校验：tap 锚点 + 关键签名 + 测试 ──
say "校验 tap 依赖的日志锚点"
FAILED=0
check_anchor() {
  local label="$1" pattern="$2" file="$3"
  if grep -q "$pattern" "$OAS/$file" 2>/dev/null; then
    printf '    ✓ %s\n' "$label"
  else
    printf '    ✗ %s（在 %s 里找不到）\n' "$label" "$file"
    FAILED=1
  fi
}
check_anchor "任务开始"     'Scheduler: Start task'                    script.py
check_anchor "任务结束"     'Scheduler: End task'                      script.py
check_anchor "人工接管"     'Request human takeover'                   script.py
check_anchor "错误截图路径" '保存详细错误的日志和截图到路径'              script.py

if grep -q '^def func(config: str, state_queue: multiprocessing.Queue, log_pipe_in)' \
        "$OAS/module/server/script_process.py" 2>/dev/null; then
  printf '    ✓ script_process.func 签名\n'
else
  printf '    ✗ script_process.func 签名变了（OAS server 脚本接口可能不兼容）\n'
  FAILED=1
fi

if [ "$FAILED" = "1" ]; then
  die "锚点校验失败 —— 上游可能改了日志格式，tap 会静默失效。
     请修正 oas-tap/oas_tap/parsers/logs.py 的正则后再同步。
     （本次未推送任何东西，可 git reset --hard 回滚这次合并）"
fi

say "跑解析器测试"
( cd "$ROOT/oas-tap" && python3 tests/test_parsers.py >/tmp/tap_test.log 2>&1 ) \
  || { tail -20 /tmp/tap_test.log; die "解析器测试失败"; }
printf '    ✓ 解析器测试通过\n'

# ── 6. 推送 ──
if [ "$DO_PUSH" = "1" ]; then
  say "推送 master 与 $CUSTOM_BRANCH"
  git push origin master --quiet
  git push origin "$CUSTOM_BRANCH" --quiet
  printf '    ✓ 已推送\n'

  say "更新 submodule 指针记录"
  ( cd "$ROOT" && ./scripts/check-oas-version.sh --update >/dev/null && echo "    ✓ scripts/oas-version.txt 已更新" )
else
  say "未推送（加 --push 才会推）"
  echo "    master       -> $(git rev-parse --short master)"
  echo "    $CUSTOM_BRANCH -> $(git rev-parse --short HEAD)"
fi

echo
echo "完成。"
