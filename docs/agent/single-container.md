# 单容器部署：OAS + gateway

> 从正在运行的 `oas` 容器迁移：见 [oas-container-migration.md](oas-container-migration.md)，
> 执行 `deploy/single-container/migrate.sh`（会备份/校验/可回滚）。

> 目标：一个容器里跑 **gateway（supervisor）** 和 **OAS server（子进程）**，不再单独跑 `oas` 容器。
> OAS server 由 gateway 的 `OasSupervisor` 拉起/重启，所以面板里的「重启/更新 OAS」
> 仍然可用，不需要 docker socket。仍然是**两套 Python venv**：OAS 用 3.10 依赖，
> gateway 用独立 venv，只通过 `127.0.0.1:22267` HTTP + 共享 `log/events` 通信；
> OASX 默认监听 `0.0.0.0:22267`，可用 `OAS_WEB_HOST` 收回本机。
>
> **不要**把 gateway 和 OAS 合成一个 Python 进程（依赖冲突、崩溃域耦合）。
> `OAS_PROC_MODE=1`/ProcManager 已移除；见文末。

## 架构

```
┌──────────────────────────── oas-gate 容器 ────────────────────────────┐
│                                                                       │
│  gateway (venv, supervisor) ──spawn──▶ OAS server (python 3.10)        │
│  192.168.1.208:8765 / 172.31.99.3:8765  192.168.1.208:22267           │
│         │                                                  │          │
│         └──── log/events (共享卷，tap 写 / gateway 读) ─────┘          │
│                                                                       │
│  挂载：OAS 代码/配置/日志、gateway 的 cockpit.db / ai-settings / token  │
└───────────────────────────────────────────────────────────────────────┘
                    br0 (192.168.1.208)        yys-gate (172.31.99.3)
                         │                              │
              模拟器 ADB (192.168.1.206/207)      宿主机 / 面板访问
```

## 0. 迁移前备份

```bash
tar czf oas-migration-$(date +%F).tgz \
  /mnt/disk1/appdata/yys-unraid-redroid/OnmyojiAutoScript/config \
  /mnt/disk1/appdata/yys-unraid-redroid/OnmyojiAutoScript/log/events \
  /root/oas-gate/gateway/engine/cockpit.db \
  /root/oas-gate/gateway/ai-settings.json \
  /root/oas-gate/gateway/oas-service.json
```

## 1. 停掉旧的两套

```bash
# 宿主机 gateway 进程
pkill -f 'uvicorn main:app' || true
pkill -f '[u]vicorn.run' || true

# 旧 OAS 容器（compose 栈 yys）
cd /mnt/disk1/appdata/yys-unraid-redroid
docker compose stop oas
```

确认 8765 / 22267 都没人监听：

```bash
# 新容器不占宿主机端口，面板走 192.168.1.208:8765
```

## 2. 构建前端和镜像

```bash
cd /root/oas-gate
(cd web && npm ci && npm run build)          # 必须先生成 web/dist

docker build -f deploy/single-container/Dockerfile -t oas-gate:local .
```

镜像底座直接复用现有 `yys-oas:local`（已含 Python 3.10、OAS 依赖、adb），
只额外加 gateway venv 和 `web/dist`。

## 3. 准备挂载文件

如果这些文件不存在，先创建空文件（否则 Docker 会建成目录）：

```bash
touch /root/oas-gate/gateway/engine/cockpit.db
[ -f /root/oas-gate/gateway/ai-settings.json ] || echo '{}' > /root/oas-gate/gateway/ai-settings.json
[ -f /root/oas-gate/gateway/oas-service.json ] || echo '{}' > /root/oas-gate/gateway/oas-service.json
mkdir -p /root/oas-gate/log
```

## 4. 启动

```bash
cd /root/oas-gate
docker compose -f deploy/single-container/docker-compose.yml up -d
docker logs -f oas-gate
```

正常日志顺序：

```
[entrypoint] OAS_ROOT=/app/OnmyojiAutoScript accounts='LEVEL MAVEL' ...
Start scheduler loop: LEVEL
Start scheduler loop: MAVEL
INFO: Uvicorn running on http://0.0.0.0:8765
```

OASX 默认监听 `0.0.0.0:22267`，局域网地址是 `http://192.168.1.208:22267`；
不需要 OASX 时把 compose 的 `OAS_WEB_HOST` 改成 `127.0.0.1`，并在防火墙层面限制 22267。
gateway 面板地址是 `http://192.168.1.208:8765`（宿主机内部可用 `http://172.31.99.3:8765`）。

## 5. 验收

```bash
curl -s http://172.31.99.3:8765/api/health | python3 -m json.tool | head -30
curl -s http://172.31.99.3:8765/api/accounts | python3 -m json.tool | head

# 宿主机上的 doctor：容器名不一样了
OAS_CONTAINER=oas-gate ./scripts/doctor.sh --json
./scripts/smoke.sh --json
```

期望：

- `/api/health` 的 `oas_mode` 为 `native`（容器内没有 docker，但 OAS HTTP 通）；
- 账号能列出来，时间轴/日志开始有事件；
- `doctor` 的 `oas_container` 可能为 `null`（没 docker），只要 `oas_server` 通就不算错。

OAS 管理接口不再要求访问令牌，直接：

```bash
curl -s http://192.168.1.208:8765/api/oas/status
```

自动更新与补丁状态：

```bash
curl -s http://192.168.1.208:8765/api/oas/auto-update
curl -s http://192.168.1.208:8765/api/oas/patches
```

补丁目录通过 bind mount 持久化：

```text
/root/oas-gate/oas-patches → /opt/oas-gate/oas-patches
```

## 6. 已知边界（迁移前必须接受）

| 能力 | 单容器模式 |
|---|---|
| gateway Web / API | ✅ `192.168.1.208:8765` |
| 账号 start/stop / AI / 日志 / 历史 | ✅ |
| 配置页 / schema / 热加载 | ✅（走容器内 127.0.0.1:22267） |
| 弹窗模板学习 | ✅（写 OAS 挂载目录） |
| 服务页「重启 / 更新 OAS」 | ✅ gateway 直接重启 OAS server 子进程（不需要 docker） |
| OAS 代码更新 | ✅ 服务页 fetch/checkout/ff-only + 重启 OAS server |
| OAS 自动更新 | ✅ 每日 05:20 窗口，账号空闲时 fetch upstream/dev + 重放本地补丁 |
| 本地补丁 | ✅ `oas-patches/manifest.json`，挂载到宿主 |
| OASX（OAS 自己的 WebUI） | `192.168.1.208:22267`；可改 127.0.0.1 关闭 |
| 重启整个容器 | ❌ 面板不能重启自己；用 docker restart / compose |
| 改 OAS requirements | ❌ 需要重建镜像（依赖装在镜像里） |
| 更新 gateway | 重建镜像 |

面板的「重启/更新 OAS」走 gateway 的 supervisor，不需要 docker.sock；
只有“重启整个容器/重建镜像”这类操作需要宿主机做。

## 7. 回滚

```bash
cd /root/oas-gate
docker compose -f deploy/single-container/docker-compose.yml down
# 回到旧模式
cd /mnt/disk1/appdata/yys-unraid-redroid && docker compose up -d oas
cd /root/oas-gate && gateway/.venv/bin/python gateway/agent_cli.py gateway start
```

## 8. 代码自持：OAS 目录可以是空卷

当前主路径是宿主机目录 bind mount，而不是命名卷：

```text
外部源: https://github.com/nearaura/OnmyojiAutoScript.git
分支:   dev
本地补丁: /root/oas-gate/oas-patches
OAS 目录: /mnt/disk1/appdata/yys-unraid-redroid/OnmyojiAutoScript
```

自动更新会把 OAS 重置到 upstream/dev 的某个 commit，再按 manifest 重放本仓库补丁。
不要再用旧 `refreshcoder/...@local-patches` 作为主路径。

## 9. ProcManager 已移除

`OAS_PROC_MODE=1` 以及 gateway 直接拉起每账号脚本的 `ProcManager` 已删除。
原因：它会绕过 OAS server 的调度/队列/HTTP API，配置页和热加载都不可用，
还容易和 OAS server 抢同一个模拟器。现在只有两种执行面：

- `OAS_SUPERVISED=1`：gateway 托管 OAS server（单容器，推荐）；
- 外部 OAS server：gateway 通过 `OAS_SERVER_URL` 调用（Docker/原生）。
