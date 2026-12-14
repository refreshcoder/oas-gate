# OAS Cockpit / OAS Gate

OnmyojiAutoScript 的外部控制面：**单容器 gateway + OAS**，外部 OAS 源与本地补丁分离。

## 当前部署（2026-12-14）

| 项目 | 当前值 |
|---|---|
| 访问地址 | `http://192.168.1.208:8765` |
| 部署方式 | 单容器 `oas-gate`（gateway 托管 OAS server） |
| 外部 OAS 源 | `https://github.com/nearaura/OnmyojiAutoScript.git`，分支 `dev` |
| 本地补丁 | `oas-patches/`，运行时挂载到容器 `/opt/oas-gate/oas-patches` |
| OAS 代码目录 | `/mnt/disk1/appdata/yys-unraid-redroid/OnmyojiAutoScript` |
| 自动更新 | 每天 05:20 起窗口内，账号空闲时 fetch → 重放补丁 → 重启并健康检查 |
| OAS 管理鉴权 | 无访问令牌；与 OASGate 同源 |
| 日报 | 每天 00:05，`/data/reports/` + Server 酱推送 |
| 测试 | gateway 26 套，`./scripts/test-all.sh gateway` |

> 不再使用 `vendor/oas` 子模块和 `local-patches` 分支作为主路径。
> OAS 以外部源 `upstream/dev` 为 base，本地补丁由本仓库 `oas-patches/` 管理。

## 架构

```text
外部源 nearaura/OnmyojiAutoScript@dev
        │
        ├─ oas-patches/（0001...0007，manifest 记录 base）
        │
        ▼
OAS 工作区（host 目录，保留 config/log）
        │
        ▼
oas-gate 容器
  ├─ gateway（FastAPI + WebSocket + SQLite）
  └─ OAS server（Python 3.10 子进程）
        │
        ▼
浏览器 http://192.168.1.208:8765
```

容器使用双网络：

- `br0`：`192.168.1.208`，访问模拟器 ADB（`192.168.1.206/207`）；
- `gate`：`172.31.99.3`，宿主/容器内部访问 gateway/OAS HTTP。

## 快速开始

```bash
cd /root/oas-gate
./deploy/single-container/migrate.sh build
docker compose -f deploy/single-container/docker-compose.yml up -d
```

访问：

```text
http://192.168.1.208:8765
```

不要再启动 `web` 的 Vite 开发服务器作为日常入口；生产入口是容器的 `8765`。

## OAS 自动更新

实现：`gateway/engine/oas_auto_update.py`

每天 05:20 起，在 2 小时窗口内等待账号空闲后执行：

```text
git fetch upstream
→ 取 upstream/dev
→ 重置 OAS 到目标 base
→ 按 oas-patches/manifest.json 顺序 git apply --3way
→ 更新 manifest.base
→ 重启 OAS 单容器
→ 健康检查
```

任何一步失败：

```text
回滚 OAS 代码到更新前 commit
恢复旧 manifest
重启旧 OAS
记录失败原因
```

面板入口：

```text
OAS 服务 → 自动更新 OAS
  - 启用/关闭
  - 时间
  - remote / branch
  - 保存设置
  - 检查并立即更新
```

接口：

```text
GET  /api/oas/auto-update
PUT  /api/oas/auto-update
POST /api/oas/auto-update/run
```

## 日报

新的日报 v2 每天 00:05 生成：

```text
/data/reports/YYYY-MM-DD.json
/data/reports/YYYY-MM-DD.md
```

接口：

```text
GET /api/report/daily/v2?date=YYYY-MM-DD&format=text
POST /api/report/daily/v2/push
```

缺失字段显示 `—`，不伪造。旧的 `.ops/daily-report.py` 定时推送已禁用。

## AI 托管

AI 不是对话框，是**事件驱动的受控运维决策器**：

- 错误先分级自动修复：游戏客户端走 ADB，OAS 自身问题走单配置重启；
- 同一错误指纹重复出现才触发 AI；
- AI 读取整个 OASGate 的账号、错误和日志上下文；
- 只允许从 `actions[]` 中挑选可执行动作；
- `report` 模式只给建议，`auto` 模式才执行；
- 失败/无合适动作时回到通知中心。

配置入口：顶栏 AI 托管。额度是 OASGate 全局共享。

## 通知与错误

- 错误不再用账号页处方卡阻断操作；
- 错误收进通知中心，配置详情页顶部有 🔔；
- 通知不显示确认/跳过/忽略等操作按钮；
- 自动修复完成后显示渠道：
  - 已通过「ADB 重启游戏客户端」自动修复
  - 已通过「OAS 单配置重启」自动修复

## 目录

```text
gateway/          FastAPI、事件投影、OAS 服务管理、自动更新、日报
web/              Svelte 5 前端
oas-tap/          零侵入事件采集
oas-patches/      外部 OAS 本地补丁栈 + manifest
deploy/           Docker/单容器部署
scripts/          自检、状态、测试、历史脚本
docs/             agent/运维/部署文档
```

## 测试

```bash
./scripts/test-all.sh gateway
cd web && npx vite build
```

当前期望：

```text
gateway 26 套全过
vite build 通过
```

## OAS 管理接口

OAS 服务管理接口不再要求访问令牌：

```text
GET  /api/oas/status
GET  /api/oas/branches
GET  /api/oas/versions
POST /api/oas/update
POST /api/oas/version
POST /api/oas/action
GET  /api/oas/logs
GET/PUT /api/oas/patches...
GET/PUT /api/oas/auto-update
```

**没有鉴权意味着只应放在内网/Tailscale**；不要直接把 8765 暴露到公网。

## 文档

- [AGENTS.md](AGENTS.md)：agent 操作契约
- [docs/agent/manifest.json](docs/agent/manifest.json)：机器可读清单
- [docs/agent/single-container.md](docs/agent/single-container.md)：单容器部署
- [docs/agent/operate.md](docs/agent/operate.md)：日常操作

## License

MIT
