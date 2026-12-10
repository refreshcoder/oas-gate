# 升级与回滚（给 agent）

> 升级分两条独立链路：**gateway（本项目）** 和 **OAS（游戏引擎）**。
> 不要在一次操作里同时升级两者；先升一个，验收，再升另一个。

## 0. 升级前

```bash
./scripts/doctor.sh --json
./scripts/status.sh --json
```

- `status.accounts` 里有 `RUNNING` → **不要**升级 OAS；
- 记录当前版本：

```bash
git -C <OAS_ROOT> rev-parse --short HEAD   # OAS
git -C /root/oas-gate rev-parse --short HEAD  # gateway
```

## 1. 升级 gateway

```bash
cd /root/oas-gate
git pull --ff-only
gateway/.venv/bin/pip install -q -r gateway/requirements.txt
(cd web && npx vite build)
pkill -f '[u]vicorn.run' || true
sleep 2
setsid ./scripts/gateway.sh </dev/null >/tmp/gateway.log 2>&1 &
```

等待 `/api/health` 可访问（首次 30–40 秒）：

```bash
for i in $(seq 1 30); do curl -sf http://127.0.0.1:8765/api/health >/dev/null && break; sleep 2; done
./scripts/smoke.sh --json
```

回滚：

```bash
git reset --hard <上一个 gateway commit>
(cd web && npx vite build)
# 重启 gateway
```

### 注意

- gateway 的 `ai-settings.json` / `oas-service.json` / `cockpit.db` 已被 gitignore，升级不会覆盖；
- 升级后 token 仍在 `gateway/oas-service.json`，不会变。

## 2. 升级 OAS

**唯一推荐入口**：面板「服务 → 仓库与分支 → 更新并重启」，或 API：

```bash
TOKEN=$(python3 -c "import json;print(json.load(open('gateway/oas-service.json'))['token'])")
curl -s -X POST -H "X-OAS-Token: $TOKEN" -H 'Content-Type: application/json' \
  -d '{"remote":"origin","branch":"local-patches","restart":true}' \
  http://127.0.0.1:8765/api/oas/update
```

行为：

1. 检查账号空闲（RUNNING/PREPARING 拒绝，除非 `force`）；
2. `git fetch <remote> --prune`；
3. `git merge --ff-only <remote>/<branch>` —— **只能快进**；
4. 重启 `oas` 容器；
5. 等 OAS HTTP `/script/test` 健康检查；
6. 失败：自动 `git reset --hard` 到更新前 commit + 重启，返回错误。

### 分支 / 仓库切换

```bash
# 看分支
curl -s -H "X-OAS-Token: $TOKEN" http://127.0.0.1:8765/api/oas/branches

# 切换分支（工作区 dirty 会拒绝）
curl -s -X POST -H "X-OAS-Token: $TOKEN" -H 'Content-Type: application/json' \
  -d '{"branch":"local-patches"}' http://127.0.0.1:8765/api/oas/checkout

# 改 remote 地址
curl -s -X POST -H "X-OAS-Token: $TOKEN" -H 'Content-Type: application/json' \
  -d '{"name":"origin","url":"https://github.com/refreshcoder/OnmyojiAutoScript.git"}' \
  http://127.0.0.1:8765/api/oas/remote
```

注意：`git checkout origin/xxx` 会进入 detached HEAD；优先切**本地分支**。

### 分叉怎么办

`git merge --ff-only` 失败 = 本地分支和远端分叉了。**不要**让 agent 自动 reset。

```bash
git -C <OAS_ROOT> log --oneline --graph --decorate -20
git -C <OAS_ROOT> status
```

由人决定 merge/rebase；合并冲突时保留本地补丁（`local-patches`）与上游修复。

### 依赖变更

如果更新改动了 `requirements.txt`，只重启容器不够，需要重建镜像：

```bash
cd /path/to/yys-compose
docker compose build oas
docker compose up -d oas
```

当前面板的「更新并重启」**不会**自动重建镜像，这是已知限制。

## 3. 升级后验收

```bash
./scripts/doctor.sh --json
./scripts/status.sh --json
./scripts/smoke.sh --json
```

OAS 侧额外确认：

```bash
docker logs oas --tail 100
curl -s http://127.0.0.1:8765/api/accounts | head
```

确认账号状态、事件流（时间轴/日志）恢复。

## 4. 版本与回滚点

- OAS 分支 `local-patches` 是自维护定制，`master` 是上游精确副本；
- 升级前记下 `git rev-parse HEAD`；回滚用 `git reset --hard <old>` + 重启；
- 不要用 `git pull` 直接覆盖 `local-patches` 的本地补丁。
