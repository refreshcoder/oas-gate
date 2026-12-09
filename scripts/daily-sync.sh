#!/usr/bin/env bash
# 每日自动同步上游 OAS：合并 → 门禁 → 部署 → 健康检查 → 推送 → 通知。
#
# 设计原则（与 docs/DAILY-SYNC.md 一致）：
#   1. 只在「所有账号空闲」时动手，绝不在任务跑到一半时换代码；
#   2. 合并冲突一律中止并回滚，不自动取舍（上游修复和本地补丁同样重要）；
#   3. 先部署、健康检查通过后才推送 —— 线上跑过的才算数；
#   4. 任何一步失败都回到同步前的 commit 和运行态，并通知到人。
#
# 用法：
#   ./scripts/daily-sync.sh              # 正常同步（systemd timer 每天调用）
#   ./scripts/daily-sync.sh --check      # 只报告：有没有上游更新、当前是否空闲
#   ./scripts/daily-sync.sh --force      # 跳过空闲等待（人工维护窗口用）
#
# 配置：默认读 /etc/oas-gate/daily-sync.env（样例见 scripts/daily-sync.env.example），
#       可用 OAS_SYNC_CONFIG 指向别的文件。环境变量优先于配置文件。
set -uo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
OAS="$ROOT/vendor/oas"
CONFIG_FILE="${OAS_SYNC_CONFIG:-/etc/oas-gate/daily-sync.env}"

# shellcheck disable=SC1090
[ -f "$CONFIG_FILE" ] && . "$CONFIG_FILE"

GATEWAY_URL="${GATEWAY_URL:-http://127.0.0.1:8765}"
DEPLOY_MODE="${DEPLOY_MODE:-docker}"            # off | docker | custom
OAS_CONTAINER_PREFIX="${OAS_CONTAINER_PREFIX:-oas-}"
GATEWAY_RESTART_CMD="${GATEWAY_RESTART_CMD:-}"
DEPLOY_CMD="${DEPLOY_CMD:-}"                    # DEPLOY_MODE=custom 时必填
PUSH="${PUSH:-1}"                               # 1 = 推送 fork 与 submodule 指针
WAIT_IDLE_SECONDS="${WAIT_IDLE_SECONDS:-1800}"  # 最多等 30 分钟空闲窗口
IDLE_POLL_SECONDS="${IDLE_POLL_SECONDS:-60}"
HEALTH_TIMEOUT="${HEALTH_TIMEOUT:-90}"
RUN_GATEWAY_TESTS="${RUN_GATEWAY_TESTS:-0}"    # 1 = 额外跑 gateway 单测（较慢）
NOTIFY_URL="${NOTIFY_URL:-}"                    # 如 https://sctapi.ftqq.com/<key>.send
NOTIFY_ON="${NOTIFY_ON:-conflict,failure}"      # 逗号分隔：success,conflict,failure,defer
LOG_FILE="${LOG_FILE:-$ROOT/log/daily-sync.log}"
LOCK_FILE="${LOCK_FILE:-$ROOT/.git/oas-daily-sync.lock}"
DEPLOYED_FILE="${DEPLOYED_FILE:-$ROOT/.git/oas-deployed-sha}"
GIT_NAME="${GIT_NAME:-oas-daily-sync}"
GIT_EMAIL="${GIT_EMAIL:-oas-daily-sync@localhost}"

CHECK_ONLY=0
FORCE=0
for arg in "$@"; do
  case "$arg" in
    --check) CHECK_ONLY=1 ;;
    --force) FORCE=1 ;;
    -h|--help)
      sed -n '2,20p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'
      exit 0
      ;;
    *) echo "未知参数：$arg" >&2; exit 2 ;;
  esac
done

mkdir -p "$(dirname "$LOG_FILE")" 2>/dev/null || LOG_FILE=/dev/null
touch "$LOG_FILE" 2>/dev/null || LOG_FILE=/dev/null

log() {
  local line
  line="$(date '+%F %T') [$1] ${*:2}"
  printf '%s\n' "$line"
  printf '%s\n' "$line" >>"$LOG_FILE" 2>/dev/null || true
}
say() { log INFO "$*"; }
warn() { log WARN "$*"; }
die() { log ERROR "$*"; exit 1; }

TAG=""
notify() {
  local title="$1" body="$2"
  [ -n "$NOTIFY_URL" ] || return 0
  case ",$NOTIFY_ON," in
    *",$TAG,"*) ;;
    *) return 0 ;;
  esac
  if curl -fsS -m 10 -X POST "$NOTIFY_URL" \
      --data-urlencode "title=$title" \
      --data-urlencode "desp=$body" >/dev/null 2>&1; then
    say "已通知：$title"
  else
    warn "通知失败：$title"
  fi
}

# ── 互斥：同一时刻只允许一个同步在跑 ─────────────────────────────
take_lock() {
  command -v flock >/dev/null 2>&1 || { warn "没有 flock，跳过互斥"; return 0; }
  exec 9>"$LOCK_FILE" || return 1
  flock -n 9 || return 1
}

# ── 空闲判定：直接问 gateway，不猜 ───────────────────────────────
# 返回 0=空闲 1=一直忙 2=gateway 不可达（无法确认，保守起见不动手）
wait_idle() {
  local deadline=$((SECONDS + WAIT_IDLE_SECONDS)) json running
  while :; do
    if ! json="$(curl -fsS -m 5 "$GATEWAY_URL/api/accounts" 2>/dev/null)"; then
      warn "gateway 不可达（$GATEWAY_URL），无法确认账号是否在跑"
      return 2
    fi
    running="$(printf '%s' "$json" | grep -oE '"state": *"RUNNING"' | wc -l | tr -d ' ')"
    [ "$running" = "0" ] && return 0
    [ "$SECONDS" -ge "$deadline" ] && { warn "等待空闲超时（仍有 $running 个账号在跑）"; return 1; }
    say "有 $running 个账号在跑，${IDLE_POLL_SECONDS}s 后重试"
    sleep "$IDLE_POLL_SECONDS"
  done
}

# ── 预检 ─────────────────────────────────────────────────────────
preflight() {
  [ -d "$ROOT/.git" ] || die "$ROOT 不是 git 仓库"
  [ -f "$OAS/script.py" ] || die "vendor/oas 未检出（git submodule update --init）"

  # 自动化跑在无人值守环境里，git 身份必须存在，否则 merge 会直接失败
  git -C "$OAS" config user.name  >/dev/null 2>&1 || git -C "$OAS" config user.name  "$GIT_NAME"
  git -C "$OAS" config user.email >/dev/null 2>&1 || git -C "$OAS" config user.email "$GIT_EMAIL"
  git -C "$ROOT" config user.name  >/dev/null 2>&1 || git -C "$ROOT" config user.name  "$GIT_NAME"
  git -C "$ROOT" config user.email >/dev/null 2>&1 || git -C "$ROOT" config user.email "$GIT_EMAIL"

  # submodule 检出后通常是 detached HEAD；必须先回到 local-patches，
  # 否则 sync-upstream.sh 的合并会提交在游离 HEAD 上
  [ "$(git -C "$OAS" branch --show-current)" = "local-patches" ] \
    || git -C "$OAS" checkout -q local-patches \
    || die "无法切到 local-patches 分支"

  local dirty
  dirty="$(git -C "$OAS" status --porcelain | grep -v 'config/template.json' || true)"
  [ -z "$dirty" ] || { printf '%s\n' "$dirty" >&2; die "vendor/oas 工作区不干净，先提交或清理"; }

  [ -z "$(git -C "$OAS" rev-parse -q --verify MERGE_HEAD)" ] || die "vendor/oas 有未完成的合并，先处理"
}

deployed_sha() { [ -f "$DEPLOYED_FILE" ] && tr -d '[:space:]' <"$DEPLOYED_FILE" || echo ""; }

pending_push() {
  local ahead
  ahead="$(git -C "$OAS" rev-list --count origin/local-patches..HEAD 2>/dev/null || echo 0)"
  [ "$ahead" -gt 0 ] && return 0
  [ -n "$(git -C "$ROOT" status --porcelain -- vendor/oas scripts/oas-version.txt)" ]
}

# ── 部署 ─────────────────────────────────────────────────────────
restart_containers() {
  command -v docker >/dev/null 2>&1 || { warn "没有 docker，跳过 OAS 容器重启"; return 0; }
  local ids
  ids="$(docker ps -q --filter "name=${OAS_CONTAINER_PREFIX}" 2>/dev/null)"
  [ -n "$ids" ] || { warn "没有找到 ${OAS_CONTAINER_PREFIX}* 容器"; return 0; }
  # shellcheck disable=SC2086
  docker restart $ids >/dev/null || return 1
  say "已重启 OAS 容器：$(echo $ids | wc -w | tr -d ' ') 个"
}

restart_gateway() {
  if [ -z "$GATEWAY_RESTART_CMD" ]; then
    warn "未配置 GATEWAY_RESTART_CMD，gateway 未重启（新任务模型可能要到下次重启才生效）"
    return 0
  fi
  bash -c "$GATEWAY_RESTART_CMD" || return 1
  say "已执行 gateway 重启命令"
}

health_check() {
  local i
  for i in $(seq 1 $((HEALTH_TIMEOUT / 3))); do
    if curl -fsS -m 3 "$GATEWAY_URL/api/accounts" >/dev/null 2>&1; then
      say "gateway 健康检查通过"
      return 0
    fi
    sleep 3
  done
  warn "gateway 在 ${HEALTH_TIMEOUT}s 内没有恢复"
  return 1
}

deploy() {
  case "$DEPLOY_MODE" in
    off) say "DEPLOY_MODE=off，只合并不部署"; return 0 ;;
    custom)
      [ -n "$DEPLOY_CMD" ] || { warn "DEPLOY_MODE=custom 但 DEPLOY_CMD 为空"; return 1; }
      bash -c "$DEPLOY_CMD" || return 1
      ;;
    docker)
      restart_containers || return 1
      restart_gateway || return 1
      ;;
    *) warn "未知 DEPLOY_MODE：$DEPLOY_MODE"; return 1 ;;
  esac
  health_check
}

rollback() {
  local prev="$1" prev_branch="$2" prev_master="$3"
  warn "回滚 OAS 到 $prev"
  git -C "$OAS" merge --abort >/dev/null 2>&1 || true
  git -C "$OAS" checkout -q "$prev_branch" 2>/dev/null || true
  git -C "$OAS" reset --hard "$prev" >/dev/null || warn "回滚失败，需要人工处理"
  # 让 master 也回到同步前，保证下次还能重试（否则 upstream 已快进，脚本会认为「无更新」）
  git -C "$OAS" branch -f master "$prev_master" >/dev/null 2>&1 || true
  [ "$DEPLOY_MODE" = "off" ] || printf '%s\n' "$prev" >"$DEPLOYED_FILE"
  if [ "$DEPLOY_MODE" = "docker" ]; then
    restart_containers || true
    restart_gateway || true
    health_check || warn "回滚后 gateway 仍不健康"
  fi
}

push_all() {
  [ "$PUSH" = "1" ] || { say "PUSH=0，跳过推送"; return 0; }
  git -C "$OAS" push origin master local-patches || return 1
  say "已推送 refreshcoder/master 与 local-patches"
  "$ROOT/scripts/check-oas-version.sh" --update >/dev/null || return 1
  git -C "$ROOT" add vendor/oas scripts/oas-version.txt
  if ! git -C "$ROOT" diff --cached --quiet -- vendor/oas scripts/oas-version.txt; then
    git -C "$ROOT" commit -q -m "chore(oas): daily sync → ${1:0:7}（上游 ${2} 个提交）" \
      -- vendor/oas scripts/oas-version.txt || return 1
    git -C "$ROOT" push || return 1
    say "已提交并推送 submodule 指针：${1:0:7}"
  fi
}

# ── 主流程 ───────────────────────────────────────────────────────
take_lock || die "已有另一个同步在跑（$LOCK_FILE）"
preflight

if [ "$CHECK_ONLY" = "1" ]; then
  "$ROOT/scripts/sync-upstream.sh" --check || die "上游检查失败"
  wait_idle
  case $? in
    0) say "当前空闲，可以同步" ;;
    1) say "当前有账号在跑，稍后会重试" ;;
    2) say "gateway 不可达，无法确认空闲" ;;
  esac
  exit 0
fi

if [ "$FORCE" != "1" ]; then
  wait_idle
  case $? in
    0) : ;;
    1) TAG=defer; notify "OAS 每日同步：延期" "有账号一直在跑，本次跳过。"; exit 0 ;;
    2) TAG=defer; notify "OAS 每日同步：延期" "gateway 不可达，无法确认空闲，本次跳过。"; exit 0 ;;
  esac
fi

PREV="$(git -C "$OAS" rev-parse HEAD)"
PREV_BRANCH="$(git -C "$OAS" branch --show-current)"
PREV_MASTER="$(git -C "$OAS" rev-parse master 2>/dev/null || echo "$PREV")"
say "同步前：$PREV_BRANCH @ ${PREV:0:7}"

SYNC_LOG="$(mktemp)"
trap 'rm -f "$SYNC_LOG"' EXIT
if ! "$ROOT/scripts/sync-upstream.sh" >"$SYNC_LOG" 2>&1; then
  CONFLICTS="$(git -C "$OAS" diff --name-only --diff-filter=U)"
  git -C "$OAS" merge --abort >/dev/null 2>&1 || true
  git -C "$OAS" checkout -q "$PREV_BRANCH" 2>/dev/null || true
  # 只在 HEAD 真的动过时才 reset，避免误伤（例如 sync 脚本因工作区不干净提前退出）
  if [ "$(git -C "$OAS" rev-parse HEAD)" != "$PREV" ]; then
    git -C "$OAS" reset --hard "$PREV" >/dev/null 2>&1 || true
  fi
  if [ "$(git -C "$OAS" rev-parse master)" != "$PREV_MASTER" ]; then
    git -C "$OAS" branch -f master "$PREV_MASTER" >/dev/null 2>&1 || true
  fi
  if [ -n "$CONFLICTS" ]; then
    warn "合并冲突，已中止并回滚"
    printf '%s\n' "$CONFLICTS" | sed 's/^/    /' >>"$LOG_FILE"
    TAG=conflict
    notify "OAS 每日同步：需要人工合并" \
      "冲突文件：
$(printf '%s\n' "$CONFLICTS" | sed 's/^/- /')

已回滚到 ${PREV:0:7}，线上不受影响。
处理：在宿主机执行 ./scripts/sync-upstream.sh，解决冲突后 git commit，再手动跑一次本脚本。"
  else
    warn "同步失败（非冲突），已回滚"
    tail -20 "$SYNC_LOG" | sed 's/^/    /' >>"$LOG_FILE"
    TAG=failure
    notify "OAS 每日同步：失败" "已在 ${PREV:0:7} 回滚。日志尾部：
$(tail -15 "$SYNC_LOG")"
  fi
  exit 1
fi

NEW="$(git -C "$OAS" rev-parse HEAD)"
if [ "$NEW" = "$PREV" ] && ! pending_push; then
  say "上游无更新（$(git -C "$OAS" rev-parse --short master)），本次无需操作"
  exit 0
fi

NCOMMITS="$(git -C "$OAS" rev-list --count "$PREV..$NEW" 2>/dev/null || echo 0)"
SUMMARY="$(git -C "$OAS" log --format='- %h %s' "$PREV..$NEW" 2>/dev/null | head -15)"
say "合并完成：${PREV:0:7} → ${NEW:0:7}（$NCOMMITS 个提交）"

if [ "$RUN_GATEWAY_TESTS" = "1" ]; then
  if ! "$ROOT/scripts/test-all.sh" gateway >/tmp/oas-gw-tests.log 2>&1; then
    warn "gateway 单测失败，回滚"
    tail -15 /tmp/oas-gw-tests.log | sed 's/^/    /' >>"$LOG_FILE"
    rollback "$PREV" "$PREV_BRANCH" "$PREV_MASTER"
    TAG=failure
    notify "OAS 每日同步：单测失败" "已回滚到 ${PREV:0:7}。"
    exit 1
  fi
  say "gateway 单测通过"
fi

# 用「已部署 sha」标记判断要不要重启：人工解完冲突后下一次运行也能补上部署
if [ "$(deployed_sha)" != "$NEW" ]; then
  if ! deploy; then
    warn "部署失败，回滚"
    rollback "$PREV" "$PREV_BRANCH" "$PREV_MASTER"
    TAG=failure
    notify "OAS 每日同步：部署失败已回滚" "新版本 ${NEW:0:7} 部署后健康检查未通过，已回滚到 ${PREV:0:7}。
$(tail -15 "$SYNC_LOG")"
    exit 1
  fi
  [ "$DEPLOY_MODE" = "off" ] || printf '%s\n' "$NEW" >"$DEPLOYED_FILE"
fi

if ! push_all "$NEW" "$NCOMMITS"; then
  TAG=failure
  notify "OAS 每日同步：推送失败" "代码已部署（${NEW:0:7}），但推送失败。线上跑的是新版本，下次运行会重试推送。"
  exit 1
fi

TAG=success
notify "OAS 每日同步：完成" "${PREV:0:7} → ${NEW:0:7}（$NCOMMITS 个提交）
$SUMMARY

已部署并通过健康检查。"
say "完成：${PREV:0:7} → ${NEW:0:7}"
