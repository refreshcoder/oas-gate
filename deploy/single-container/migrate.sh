#!/usr/bin/env bash
# 从「独立 oas 容器 + 宿主机 gateway」迁移到「oas-gate 单容器」。
#
# 设计原则：
#   - OAS 代码目录始终是同一个 bind mount，不搬 .git、不覆盖本地补丁；
#   - 先备份、再构建、最后才停旧容器；
#   - cutover / rollback 必须显式 --yes，默认只打印步骤；
#   - 旧 oas 容器只 stop，不 down/不删除，保留回滚。
#
# 用法：
#   ./deploy/single-container/migrate.sh preflight
#   ./deploy/single-container/migrate.sh backup
#   ./deploy/single-container/migrate.sh runtime
#   ./deploy/single-container/migrate.sh build
#   ./deploy/single-container/migrate.sh cutover --yes
#   ./deploy/single-container/migrate.sh verify
#   ./deploy/single-container/migrate.sh rollback --yes
#
# 可选环境变量：
#   OAS_DIR=/mnt/user/appdata/yys-unraid-redroid/OnmyojiAutoScript
#   OLD_COMPOSE=/mnt/user/appdata/yys-unraid-redroid/docker-compose.yml
#   OLD_CONTAINER=oas  NEW_CONTAINER=oas-gate
#   BACKUP_ROOT=/root/oas-migration-YYYY-MM-DD
#   ALLOW_DIRTY=1        # 允许 OAS 工作区有未提交的 tracked 改动（不推荐）
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
COMPOSE="$ROOT/deploy/single-container/docker-compose.yml"
GATEWAY="$ROOT/gateway"
PY="$GATEWAY/.venv/bin/python"
OAS="${OAS_DIR:-/mnt/user/appdata/yys-unraid-redroid/OnmyojiAutoScript}"
OLD_COMPOSE="${OLD_COMPOSE:-/mnt/user/appdata/yys-unraid-redroid/docker-compose.yml}"
OLD_CONTAINER="${OLD_CONTAINER:-oas}"
NEW_CONTAINER="${NEW_CONTAINER:-oas-gate}"
BACKUP_ROOT="${BACKUP_ROOT:-/root/oas-migration-$(date +%F)}"
RUNTIME="$ROOT/runtime"
if [ ! -d "$BACKUP_ROOT" ] && [ -f "$RUNTIME/backup-path" ]; then
  BACKUP_ROOT="$(cat "$RUNTIME/backup-path")"
fi
TOKEN_FILE="$GATEWAY/oas-service.json"
NEW_LAN_IP="${NEW_LAN_IP:-192.168.1.208}"
NEW_GATE_IP="${NEW_GATE_IP:-172.31.99.3}"
GATEWAY_URL="${GATEWAY_URL:-http://$NEW_GATE_IP:8765}"
OAS_HTTP_URL="${OAS_HTTP_URL:-http://$NEW_GATE_IP:22267}"
HOST_GATEWAY_URL="http://127.0.0.1:8765"
DB="$GATEWAY/engine/cockpit.db"
GIT=(git -C "$OAS")

c_red=$'\033[31m'; c_grn=$'\033[32m'; c_ylw=$'\033[33m'; c_dim=$'\033[2m'; c_off=$'\033[0m'
say()  { printf '%s\n' "$*"; }
ok()   { printf '  %s✓%s %s\n' "$c_grn" "$c_off" "$*"; }
warn() { printf '  %s!%s %s\n' "$c_ylw" "$c_off" "$*"; }
die()  { printf '%s✗ %s%s\n' "$c_red" "$*" "$c_off" >&2; exit 1; }
hr()   { printf '\n%s── %s ──%s\n' "$c_dim" "$*" "$c_off"; }

need_cmd() {
  command -v "$1" >/dev/null 2>&1 || die "缺少命令：$1"
}

need_root() {
  [ "$(id -u)" = "0" ] || die "需要 root 运行（宿主机上执行）"
}

tracked_dirty() {
  [ -n "$("${GIT[@]}" status --porcelain --untracked-files=no)" ]
}

old_running() {
  [ "$(docker inspect -f '{{.State.Running}}' "$OLD_CONTAINER" 2>/dev/null || echo false)" = "true" ]
}

new_running() {
  [ "$(docker inspect -f '{{.State.Running}}' "$NEW_CONTAINER" 2>/dev/null || echo false)" = "true" ]
}

wait_health() {
  local n=0
  while [ $n -lt 120 ]; do
    if curl -fsS --max-time 3 "$GATEWAY_URL/api/health" >/dev/null 2>&1; then
      return 0
    fi
    n=$((n+1)); sleep 1
  done
  return 1
}

cmd_preflight() {
  need_root
  hr "preflight"
  for c in git docker curl node npm ss; do need_cmd "$c"; done
  [ -x "$PY" ] || die "gateway venv 不存在：$PY（先 ./scripts/bootstrap.sh）"
  [ -d "$OAS/.git" ] || die "OAS 目录不是 git 仓库：$OAS"
  [ -f "$COMPOSE" ] || die "缺少 compose：$COMPOSE"
  ok "OAS 目录：$OAS"

  local branch head dirty
  branch="$("${GIT[@]}" rev-parse --abbrev-ref HEAD)"
  head="$("${GIT[@]}" rev-parse --short HEAD)"
  dirty="$("${GIT[@]}" status --porcelain --untracked-files=no)"
  say "     branch=$branch head=$head"
  if [ -n "$dirty" ]; then
    warn "tracked 工作区有未提交改动："
    printf '%s\n' "$dirty" | sed 's/^/       /'
    warn "先提交/stash 再 cutover；否则只能 ALLOW_DIRTY=1（不推荐）"
  else
    ok "tracked 工作区干净"
  fi

  local ahead
  ahead="$("${GIT[@]}" rev-list --count "origin/local-patches..HEAD" 2>/dev/null || echo '?')"
  say "     local-patches 领先 origin：$ahead 个提交（本地补丁）"
  if [ "$ahead" != "?" ] && [ "$ahead" -gt 0 ]; then
    warn "存在未推送的本地补丁；迁移不会动它们，但也别在迁移前后 git reset/clean"
  fi

  if docker inspect "$OLD_CONTAINER" >/dev/null 2>&1; then
    ok "旧容器存在：$OLD_CONTAINER（$(docker inspect -f '{{.State.Status}}' "$OLD_CONTAINER")）"
    docker inspect -f '     image={{.Config.Image}} cmd={{join .Config.Cmd " "}}' "$OLD_CONTAINER" || true
    docker inspect -f '{{range .Mounts}}     mount {{.Source}} -> {{.Destination}}\n{{end}}' "$OLD_CONTAINER" || true
  else
    warn "旧容器 $OLD_CONTAINER 不存在（可能已经迁移过）"
  fi

  if ss -ltnp 2>/dev/null | grep -q ':8765'; then
    warn "8765 已被占用（通常是当前 gateway，cutover 会先停它）"
  else
    ok "8765 空闲"
  fi
  if ss -ltnp 2>/dev/null | grep -q ':22267'; then
    warn "22267 已被占用；新容器 host network 会绑定它，先确认没有别的服务"
  else
    ok "22267 空闲"
  fi

  local avail
  avail=$(df -Pk /root | awk 'NR==2{print int($4/1024/1024)}')
  [ "$avail" -ge 5 ] && ok "根分区剩余 ${avail}G" || warn "根分区剩余 ${avail}G，镜像+备份可能不够（建议 >=5G）"

  say ""
  say "下一步：$0 backup"
}

cmd_backup() {
  need_root
  hr "backup -> $BACKUP_ROOT"
  [ -d "$OAS/.git" ] || die "OAS 目录不是 git 仓库：$OAS"
  mkdir -p "$BACKUP_ROOT/container-root" "$RUNTIME"

  # 1) git bundle（所有本地分支/tag/提交）
  "${GIT[@]}" bundle create "$BACKUP_ROOT/oas-all.bundle" --all
  ok "git bundle: oas-all.bundle"

  # 2) 本地备份 tag（只打 tag，不改分支）
  local tag="backup/pre-oasgate-$(date +%F)"
  "${GIT[@]}" tag -f "$tag" local-patches >/dev/null
  ok "tag: $tag -> $("${GIT[@]}" rev-parse --short "$tag")"

  # 3) 迁移前状态
  "${GIT[@]}" rev-parse HEAD > "$BACKUP_ROOT/head.before"
  "${GIT[@]}" status --porcelain > "$BACKUP_ROOT/status.before"
  "${GIT[@]}" branch -vv > "$BACKUP_ROOT/branches.before"
  "${GIT[@]}" log --oneline -10 > "$BACKUP_ROOT/log.before"

  # 4) 配置 + 部署文件
  tar -C "$OAS" -czf "$BACKUP_ROOT/oas-config.tgz" config
  ok "OAS config 已打包"

  sha256sum "$OAS/config/LEVEL.json" "$OAS/config/MAVEL.json" "$OAS/config/deploy.yaml" \
    2>/dev/null > "$BACKUP_ROOT/config.sha256.before" || true

  # 5) 容器内可写层数据（ADB 凭据、uiautomator2）
  if docker inspect "$OLD_CONTAINER" >/dev/null 2>&1; then
    docker cp "$OLD_CONTAINER:/root/.android" "$BACKUP_ROOT/container-root/android" 2>/dev/null \
      && ok "已复制 /root/.android" || warn "旧容器没有 /root/.android（可忽略）"
    docker cp "$OLD_CONTAINER:/root/.uiautomator2" "$BACKUP_ROOT/container-root/uiautomator2" 2>/dev/null \
      && ok "已复制 /root/.uiautomator2" || warn "旧容器没有 /root/.uiautomator2（可忽略）"
    docker inspect "$OLD_CONTAINER" > "$BACKUP_ROOT/oas.inspect.json"
    docker image inspect yys-oas:local > "$BACKUP_ROOT/yys-oas.image.json" 2>/dev/null || true
    [ -f "$OLD_COMPOSE" ] && cp -a "$OLD_COMPOSE" "$BACKUP_ROOT/docker-compose.yys.yml"
  else
    warn "旧容器 $OLD_CONTAINER 不存在，跳过容器内数据"
  fi

  # 6) gateway 数据（SQLite 用 backup API，不依赖是否停服）
  if [ -f "$DB" ]; then
    "$PY" - "$DB" "$BACKUP_ROOT/cockpit.db" <<'PY'
import sqlite3, sys
src = sqlite3.connect(sys.argv[1])
dst = sqlite3.connect(sys.argv[2])
with dst:
    src.backup(dst)
dst.close(); src.close()
PY
    ok "已备份 cockpit.db"
  fi
  for f in ai-settings.json oas-service.json; do
    [ -f "$GATEWAY/$f" ] && cp -a "$GATEWAY/$f" "$BACKUP_ROOT/" && ok "已备份 $f"
  done

  printf '%s\n' "$BACKUP_ROOT" > "$ROOT/runtime/backup-path"
  ok "备份目录：$BACKUP_ROOT"
  say ""
  say "下一步：$0 runtime"
}

cmd_runtime() {
  need_root
  hr "runtime 目录"
  [ -d "$BACKUP_ROOT" ] || die "备份目录不存在：$BACKUP_ROOT（先 backup，或设置 BACKUP_ROOT）"

  mkdir -p "$RUNTIME/android" "$RUNTIME/uiautomator2" "$ROOT/log"

  if [ -d "$BACKUP_ROOT/container-root/android" ]; then
    cp -a "$BACKUP_ROOT/container-root/android/." "$RUNTIME/android/"
    chmod 700 "$RUNTIME/android" 2>/dev/null || true
    ok "ADB 凭据已放入 runtime/android"
  else
    warn "备份里没有 .android；新容器首次连接 redroid 时会重新生成 adbkey"
  fi
  if [ -d "$BACKUP_ROOT/container-root/uiautomator2" ]; then
    cp -a "$BACKUP_ROOT/container-root/uiautomator2/." "$RUNTIME/uiautomator2/"
    ok "uiautomator2 缓存已放入 runtime/uiautomator2"
  fi

  mkdir -p "$GATEWAY/engine" "$ROOT/data"
  if [ -f "$BACKUP_ROOT/cockpit.db" ]; then
    [ -f "$ROOT/data/cockpit.db" ] || cp -a "$BACKUP_ROOT/cockpit.db" "$ROOT/data/cockpit.db"
    ok "gateway DB 已放入 data/cockpit.db"
  else
    [ -e "$ROOT/data/cockpit.db" ] || touch "$ROOT/data/cockpit.db"
    warn "备份里没有 cockpit.db，已创建空 DB"
  fi
  [ -f "$GATEWAY/ai-settings.json" ] || echo '{}' > "$GATEWAY/ai-settings.json"
  [ -f "$TOKEN_FILE" ] || echo '{}' > "$TOKEN_FILE"
  ok "gateway 数据文件已就绪"

  if docker compose -f "$COMPOSE" config -q >/dev/null 2>&1; then
    ok "compose 配置合法"
  else
    die "compose 配置不合法：docker compose -f $COMPOSE config"
  fi
  say ""
  say "下一步：$0 build"
}

cmd_build() {
  need_root
  hr "build"
  ( cd "$ROOT/web" && { [ -d node_modules ] || npm ci; } && npm run build )
  ok "web/dist 已构建"
  docker build -f "$ROOT/deploy/single-container/Dockerfile" -t oas-gate:local "$ROOT"
  ok "镜像：oas-gate:local"
  say ""
  say "下一步：$0 cutover --yes（会停旧 gateway 和 oas 容器）"
}

cmd_cutover() {
  need_root
  local yes=0
  for a in "$@"; do [ "$a" = "--yes" ] && yes=1; done
  if [ "$yes" != "1" ]; then
    hr "cutover（未执行）"
    say "这会："
    say "  1) 停宿主机 gateway（释放 8765）"
    say "  2) docker compose -f $OLD_COMPOSE stop $OLD_CONTAINER"
    say "  3) docker compose -f $COMPOSE up -d"
    say "     gateway: $GATEWAY_URL   OASX: http://$NEW_LAN_IP:22267"
    say ""
    say "确认无误后执行：$0 cutover --yes"
    return 2
  fi

  hr "cutover"
  [ -d "$OAS/.git" ] || die "OAS 目录不存在"
  [ -x "$PY" ] || die "gateway venv 不存在"
  if tracked_dirty && [ "${ALLOW_DIRTY:-0}" != "1" ]; then
    die "OAS tracked 工作区有未提交改动；先提交/stash，或显式 ALLOW_DIRTY=1"
  fi
  [ -f "$BACKUP_ROOT/head.before" ] || die "没有备份：$BACKUP_ROOT（先 backup）"
  [ -e "$RUNTIME/android" ] || die "runtime/android 不存在（先 runtime）"
  docker image inspect oas-gate:local >/dev/null 2>&1 || die "镜像 oas-gate:local 不存在（先 build）"

  say "== 停旧 gateway"
  "$PY" "$GATEWAY/agent_cli.py" gateway stop || true
  for i in $(seq 1 30); do
    ss -ltnp 2>/dev/null | grep -q ':8765' || break
    sleep 1
  done
  if ss -ltnp 2>/dev/null | grep -q ':8765'; then
    die "8765 仍被占用；先查 ss -ltnp | grep 8765"
  fi
  ok "8765 已释放"

  # gateway 已停：把最新的宿主 DB 复制到新容器的 data 目录，
  # 避免只使用 backup 时的旧 DB，丢掉 backup 之后的事件历史。
  mkdir -p "$ROOT/data"
  if [ -f "$DB" ]; then
    cp -a "$DB" "$ROOT/data/cockpit.db"
    ok "已复制最新 cockpit.db -> data/cockpit.db"
  fi

  say "== 停旧 OAS 容器（保留容器和代码）"
  if docker inspect "$OLD_CONTAINER" >/dev/null 2>&1; then
    docker compose -f "$OLD_COMPOSE" stop "$OLD_CONTAINER"
    if old_running; then die "旧容器没有停下来"; fi
    ok "旧容器已停止（未删除）"
  else
    warn "旧容器不存在，跳过"
  fi

  say "== 启动新容器"
  docker compose -f "$COMPOSE" up -d
  if wait_health; then
    ok "gateway 健康检查通过"
  else
    warn "gateway 健康检查超时；查看 docker logs $NEW_CONTAINER"
    say "回滚：$0 rollback --yes"
    return 1
  fi

  say ""
  say "下一步：$0 verify"
}

cmd_verify() {
  need_root
  hr "verify"
  local fail=0

  [ -f "$BACKUP_ROOT/head.before" ] || die "没有备份基线：$BACKUP_ROOT/head.before"
  local head_before head_now
  head_before="$(cat "$BACKUP_ROOT/head.before")"
  head_now="$("${GIT[@]}" rev-parse HEAD)"
  if [ "$head_before" = "$head_now" ]; then
    ok "OAS HEAD 未变：$(printf '%.8s' "$head_now")"
  else
    warn "OAS HEAD 变了：$head_before -> $head_now"; fail=1
  fi
  say "     branch=$("${GIT[@]}" rev-parse --abbrev-ref HEAD)  本地补丁：$("${GIT[@]}" rev-list --count origin/local-patches..HEAD 2>/dev/null || echo '?') ahead"

  if tracked_dirty; then
    warn "tracked 工作区出现改动："; "${GIT[@]}" status --porcelain --untracked-files=no | sed 's/^/       /'
    fail=1
  else
    ok "tracked 工作区干净"
  fi
  "${GIT[@]}" show --stat --oneline HEAD | tail -5 | sed 's/^/     /'

  if new_running; then ok "新容器运行中：$NEW_CONTAINER"; else warn "新容器未运行"; fail=1; fi
  if docker inspect "$OLD_CONTAINER" >/dev/null 2>&1; then
    old_running && warn "旧容器仍在运行（应停止）" || ok "旧容器已停止"
  fi

  if curl -fsS --max-time 3 "$GATEWAY_URL/api/health" >/tmp/oas-migrate-health.json 2>/dev/null; then
    "$PY" - <<'PY'
import json
d=json.load(open('/tmp/oas-migrate-health.json'))
g=d.get('gateway') or {}
mode=d.get('oas_mode') or g.get('oas_mode')
print(f"     health={d.get('status')} proc_mode={g.get('proc_mode')} oas_mode={mode}")
assert d.get('status') != 'error', d
assert mode in ('supervised', 'docker', 'native'), mode
PY
    ok "gateway /api/health"
  else
    warn "gateway health 不可达"; fail=1
  fi

  local token
  token="$("$PY" -c "import json;print(json.load(open('$TOKEN_FILE')).get('token',''))" 2>/dev/null || true)"
  if [ -n "$token" ]; then
    if curl -fsS --max-time 5 -H "X-OAS-Token: $token" "$GATEWAY_URL/api/oas/status" >/tmp/oas-migrate-status.json; then
      "$PY" - <<'PY'
import json
d=json.load(open('/tmp/oas-migrate-status.json'))
c=d.get('container') or {}
print(f"     OAS container={c.get('status')} supervised={c.get('supervised')} branch={(d.get('repo') or {}).get('branch')} head={(d.get('repo') or {}).get('head')}")
PY
      ok "OAS 服务状态可读"
    else
      warn "OAS /api/oas/status 不可读（token?）"
    fi
  else
    warn "没有服务 token，跳过 /api/oas/status"
  fi

  if docker exec "$NEW_CONTAINER" adb devices >/tmp/oas-migrate-adb.txt 2>/dev/null; then
    if grep -q '192.168.1.206:5555\|192.168.1.207:5555' /tmp/oas-migrate-adb.txt; then
      ok "容器内 ADB 能看到 redroid"
    else
      warn "ADB 输出里没有 redroid（检查网络/serial）："; sed 's/^/       /' /tmp/oas-migrate-adb.txt
    fi
  else
    warn "无法执行 adb devices"
  fi

  if curl -fsS --max-time 5 "$OAS_HTTP_URL/script_menu" >/dev/null 2>&1; then
    ok "OAS HTTP :22267 可达"
  else
    warn "OAS HTTP :22267 不可达（OAS_WEB_HOST=127.0.0.1 时属正常，网关内部仍可用）"
  fi

  say ""
  if [ "$fail" = "0" ]; then
    say "${c_grn}验收通过${c_off}；建议观察 72 小时再删除旧容器。"
  else
    say "${c_red}有失败项${c_off}；查看日志：docker logs $NEW_CONTAINER，必要时 $0 rollback --yes"
    return 1
  fi
}

cmd_rollback() {
  need_root
  local yes=0
  for a in "$@"; do [ "$a" = "--yes" ] && yes=1; done
  if [ "$yes" != "1" ]; then
    say "回滚会 down 新容器、启动旧 oas、恢复宿主机 gateway。"
    say "确认：$0 rollback --yes"
    return 2
  fi
  hr "rollback"
  docker compose -f "$COMPOSE" down || true
  if docker inspect "$OLD_CONTAINER" >/dev/null 2>&1; then
    docker start "$OLD_CONTAINER"
    ok "旧 OAS 容器已启动"
  else
    die "旧容器不存在，无法自动回滚"
  fi
  "$PY" "$GATEWAY/agent_cli.py" gateway start || true
  sleep 3
  curl -fsS --max-time 5 "$HOST_GATEWAY_URL/api/health" >/dev/null \
    && ok "宿主机 gateway 已恢复" \
    || warn "gateway 尚未就绪，查看 $ROOT/log/gateway.log"
}

cmd_plan() {
  guided_plan() { cat <<'TXT'
迁移阶段：
  preflight  只读检查：git 状态、旧容器、端口、磁盘
  backup     git bundle + tag + config + .android/.uiautomator2 + cockpit.db
  runtime    runtime/android 等挂载目录、gateway 数据文件
  build      构建 web/dist 和 oas-gate:local 镜像
  cutover    停旧 gateway / 停旧 oas / 启动新容器（需 --yes）
  verify     校验 HEAD、补丁、工作区、health、ADB、OAS HTTP
  rollback   down 新容器、启动旧 oas、恢复宿主机 gateway（需 --yes）

关键约束：
  - OAS 目录始终是 bind mount，不搬 .git、不改分支、不 reset/clean
  - 旧 oas 容器只 stop，不删除；镜像保留
  - 本地补丁 7303539b（local-patches ahead 1）必须原样保留
TXT
  }
  guided_plan
  say ""
  say "当前："
  say "  OAS_DIR=$OAS"
  say "  OLD_COMPOSE=$OLD_COMPOSE"
  say "  BACKUP_ROOT=$BACKUP_ROOT"
  say "  COMPOSE=$COMPOSE"
}

usage() {
  sed -n '2,30p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'
}

case "${1:-help}" in
  preflight) shift; cmd_preflight "$@" ;;
  backup)    shift; cmd_backup "$@" ;;
  runtime)   shift; cmd_runtime "$@" ;;
  build)     shift; cmd_build "$@" ;;
  cutover)   shift; cmd_cutover "$@" ;;
  verify)    shift; cmd_verify "$@" ;;
  rollback)  shift; cmd_rollback "$@" ;;
  plan)      shift; cmd_plan "$@" ;;
  help|-h|--help) usage ;;
  *) usage; exit 2 ;;
esac
