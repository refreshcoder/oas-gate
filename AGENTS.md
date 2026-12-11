# AGENTS.md — 给第三方 agent 的操作契约

> 这是本仓库的**入口契约**。先读这一页，再按链接进入子文档。
> 目标：让外部 agent 能安全地完成安装、日常操作、升级和排障；不要求 agent 有自由 shell 权限也能完成大部分只读/受控操作。

## 0. 开工前先做三件事

按顺序运行，**不要跳过**：

```bash
./scripts/doctor.sh --json     # 环境/依赖/服务/磁盘/token 全检
./scripts/status.sh --json     # 当前 gateway、账号、OAS 容器、代码版本
./scripts/smoke.sh --json      # 只读冒烟验收（安装/更新后必跑）
```

- `doctor.sh` 退出码 `0`（ok/warn）/`1`（有 error）/`2`（缺 python3）；
- `status.sh` 只读，不改任何状态；
- `smoke.sh` 只读，失败即拒绝继续做写操作。

把这三份 JSON 的 `status`、`errors`、`checks` 作为后续判断依据，**不要凭印象**。

## 1. 这是什么

```
OAS 引擎（Docker 或原生，Python 3.10） --tap--> NDJSON 事件 --> gateway（宿主, :8765） --> Web / API
```

- **gateway**：FastAPI，`/openapi.json` 有全部接口；负责事件投影、配置、启停、OAS 服务管理；
- **OAS**：游戏自动化引擎；可以是 Docker 容器 `oas`，也可以是原生进程（Linux/Windows）；
- **一条硬规则**：gateway 不再直接拉起「每账号一个脚本进程」；账号启停只走 OAS server HTTP。单容器模式下 OAS server 由 gateway 的 supervisor 托管（`OAS_SUPERVISED=1`）。

机器可读清单见 [manifest.json](docs/agent/manifest.json)。

## 2. 常用任务

| 任务 | 命令 / 接口 |
|---|---|
| 看状态 | `./scripts/status.sh --json` |
| 自检 | `./scripts/doctor.sh --json` |
| 冒烟 | `./scripts/smoke.sh --json` |
| 启动 gateway | `python gateway/agent_cli.py gateway start`（跨平台；Linux 也可 `./scripts/gateway.sh` 前台） |
| Windows 启动/停止 | `.\scripts\gateway.ps1 start|stop|restart|status` |
| 重启 gateway | `python gateway/agent_cli.py gateway restart`（跨平台）；旧方式 `pkill -f '[u]vicorn.run'; setsid ./scripts/gateway.sh ...` |
| 重启 OAS | `POST /api/oas/action` `{"action":"restart"}`，带 `X-OAS-Token`；有任务时会被拒绝（可 `force`） |
| 更新 OAS | `POST /api/oas/update` `{"remote":"origin","branch":"local-patches"}` |
| 查看 OAS 版本 | `GET /api/oas/versions?remote=origin&branch=local-patches`，带 token |
| 切换 OAS 版本 | `POST /api/oas/version` `{"ref":"tag/commit","restart":true}`，带 token |
| 启停账号 | `POST /api/accounts/{aid}/runs` / `DELETE /api/accounts/{aid}/runs/current` |
| 读账号 | `GET /api/accounts` |
| 读配置 schema | `GET /api/accounts/{aid}/schema` |
| 任务详情 | `GET /api/accounts/{aid}/runs/{rid}` |
| 日报 | `GET /api/report/daily?format=json` |
| 健康 | `GET /api/health` |
| 服务 token 位置 | `gateway/oas-service.json`（0600，字段 `token`） |

写接口示例：

```bash
TOKEN=$(python3 -c "import json;print(json.load(open('gateway/oas-service.json'))['token'])")
curl -s -H "X-OAS-Token: $TOKEN" http://127.0.0.1:8765/api/oas/status
```

## 3. 安全红线

**允许**

- 读接口、运行 `doctor/status/smoke`；
- 通过 `/api/oas/*`（带 token）重启/更新 OAS；
- 通过账号接口启停任务、执行白名单处方动作（`skip/stop_today/retry/resume/reconnect`）。

**禁止 / 需人工确认**

- 动 `vaultwarden`、`redroid*` 容器、`dsh` 自身；
- 在 OAS 有任务运行时重启/更新 OAS（除非用户明确 force）；
- 直接把 8765 暴露到公网；除 `/api/oas/*` 外的接口目前**没有鉴权**；
- 用自由 shell 改 OAS 代码、`git reset --hard`、删除 `log/events` 或 `cockpit.db`；
- 在 gateway 里再起第二份 OAS server。

**验证义务**

任何写操作之后，必须重新跑 `smoke.sh` 和 `doctor.sh`，并报告真实输出；失败就回滚/升级为人工处理，不要声称“应该好了”。

## 4. 排障

先跑 `doctor.sh --json`，按 `errors[].code` 查 [troubleshoot.md](docs/agent/troubleshoot.md)。

最常见三类：

1. **gateway 连不上**：看 `log/gateway.log`（CLI 启动）或 `/tmp/gateway.log`（gateway.sh 启动）、8765 端口、venv 依赖；
2. **OAS 不在线**：`docker inspect oas`、`OAS_SERVER_URL`、内部桥 `yys-gate`；
3. **账号不更新/事件为空**：`OAS_EVENT_ROOT`、tap 是否注入（`PYTHONPATH`）、容器是否重启过。

## 5. 部署模式

- Linux + Docker OAS：当前实机，见 [install.md](docs/agent/install.md)；
- Linux/Windows + 原生 OAS：见 [native-oas.md](docs/agent/native-oas.md)；
- 单容器（OAS + gateway 同容器）：见 [single-container.md](docs/agent/single-container.md)；
- 从旧 oas 容器迁移：见 [oas-container-migration.md](docs/agent/oas-container-migration.md)（`deploy/single-container/migrate.sh`）
- 原生模式没有 `oas` 容器，`health` 的 `oas_mode=native`；服务页的容器重启/更新不可用。

## 6. 安装 / 升级 / 卸载

- 安装：[install.md](docs/agent/install.md)
- 日常：[operate.md](docs/agent/operate.md)
- 升级与回滚：[upgrade.md](docs/agent/upgrade.md)
- 卸载：[uninstall.md](docs/agent/uninstall.md)

## 7. 完成标准（Definition of Done）

- `doctor.sh --json`：`errors` 为空（warning 可接受，需说明）；
- `smoke.sh --json`：全部 `ok: true`；
- `status.sh --json`：gateway `status` 不是 `unreachable`；OAS 容器 `running`，或原生模式下 `oas_mode=native` 且 `oas_server` 通；
- 如果做了写操作：附上操作前后 `status` 的关键字段（branch/head/container/accounts）。

## 8. 边界与已知限制

见 [manifest.json](docs/agent/manifest.json) 的 `known_limitations`。重点：

- OAS 更新只做 fast-forward，分叉必须人工合并；
- 改 `requirements.txt` 不会自动重建 OAS 镜像；
- `/api/oas/*` 以外没有鉴权，默认只应内网访问；
- 容器模式不支持 `restart_game / restart_emulator / open_emulator`。
