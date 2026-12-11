# 安装（给 agent）

## 部署模式（先选一种）

| 模式 | 适用 | 文档 |
|---|---|---|
| Linux 原生 gateway + Docker OAS | 当前实机，推荐 | 本文 |
| Linux 原生 gateway + 原生 OAS | 宿主机已有 Python 3.10 | [native-oas.md](native-oas.md) |
| Windows 原生 gateway + 原生 OAS | Windows 游戏机 | [native-oas.md](native-oas.md) |
| 单容器（OAS + gateway） | 不想维护两个容器 | [single-container.md](single-container.md) |

本文按 Docker OAS 写；原生 OAS 的步骤、环境变量和边界见 native-oas.md。

> 目标：从空目录到 `doctor.sh` 无 error、`smoke.sh` 全过。
> 任何一步失败，**停下并读取错误输出**，不要继续下一步。

## 0. 前置条件

| 依赖 | 要求 | 检查 |
|---|---|---|
| Linux | 当前实机是 Unraid | `uname -a` |
| git | 任意近版本 | `git --version` |
| Python | ≥ 3.11（gateway 用） | `python3 --version` |
| Node | ≥ 18（构建前端） | `node --version` |
| Docker | 能运行容器（OAS 需要 Python 3.10） | `docker info` |
| curl | 任意 | `curl --version` |

磁盘至少留 2GB；gateway 默认监听 `0.0.0.0:8765`，只应放在内网。

## 1. 获取代码

```bash
git clone --recurse-submodules https://github.com/refreshcoder/oas-gate.git
cd oas-gate
./scripts/bootstrap.sh
```

`bootstrap.sh` 幂等：检出 OAS submodule、建 `gateway/.venv`、装 web 依赖。重复执行无害。

如果已有普通 clone：

```bash
git submodule update --init --recursive
./scripts/bootstrap.sh
```

## 2. 准备 OAS 引擎

OAS 必须跑在 Docker（Python 3.10），并且代码目录对 gateway 可读。

**方式 A：用仓库自带脚本（单账号、前台）**

```bash
./scripts/oas-docker.sh build
./scripts/oas-docker.sh run <账号名>
```

**方式 B：用你自己的 compose（当前实机）**

```yaml
services:
  oas:
    image: yys-oas:local
    container_name: oas
    command: ["python", "server.py", "--run", "LEVEL", "MAVEL"]
    volumes:
      - /path/to/OnmyojiAutoScript:/app/OnmyojiAutoScript:rw
      - /path/to/oas-gate/oas-tap:/app/oas-tap:ro
    environment:
      - PYTHONPATH=/app/oas-tap
```

关键点：

- OAS 代码目录里要有 `config/<账号>.json`，账号名 = 文件名；
- `log/events/` 必须可写，tap 会往这里写 NDJSON；
- gateway 访问 OAS HTTP 的地址通常不能用 macvlan 局域网地址，要用内部桥（当前实机 `172.31.99.2:22267`）。

## 3. 配置 gateway 环境

`scripts/gateway.sh` 会设置默认值，也可用环境变量覆盖：

```bash
export OAS_ROOT=/path/to/OnmyojiAutoScript
export OAS_EVENT_ROOT=$OAS_ROOT/log/events
export OAS_SERVER_URL=http://172.31.99.2:22267
export OAS_CONTAINER=oas
```

账号启停只走 OAS server HTTP；gateway 不再直接拉起 OAS 脚本进程。
单容器部署用 `OAS_SUPERVISED=1`，由 gateway 托管 OAS server。

## 4. 启动 gateway

```bash
./scripts/gateway.sh
```

后台启动：

```bash
setsid ./scripts/gateway.sh </dev/null >/tmp/gateway.log 2>&1 &
```

等待 30–40 秒（首次启动要同步 i18n / 状态），然后：

```bash
curl -s http://127.0.0.1:8765/api/health | head
```

## 5. 生成 / 获取服务 token

gateway 首次启动会生成：

```bash
cat gateway/oas-service.json   # token 字段
```

面板「服务」里粘贴一次即可；agent 调用 `/api/oas/*` 时放在 `X-OAS-Token` 头。

## 6. 验收（必须）

```bash
./scripts/doctor.sh --json
./scripts/status.sh --json
./scripts/smoke.sh --json
```

通过标准：

- `doctor`：`errors` 为空（`adb` 缺失只是 warning）；
- `smoke`：`ok: true`，所有项 `ok: true`；
- `status`：gateway 不是 `unreachable`，OAS 容器 `running`，账号能列出来。

## 常见失败分支

| 现象 | 去哪 |
|---|---|
| `doctor` 报 `DOCKER` | 启动 docker / 检查权限 |
| `OAS_CONTAINER` 不是 running | `docker logs oas --tail 100` |
| `GATEWAY` 连不上 | `tail -100 /tmp/gateway.log`；端口 8765 是否被占 |
| `EVENT_ROOT` 不存在 | 容器没挂 `log/events` 或 tap 未注入 |
| `SERVICE_TOKEN` 不存在 | gateway 没启动过 / 文件权限 |
| `smoke` 401 | token 过期或没读 `oas-service.json` |
| OAS 更新失败 | 见 [upgrade.md](upgrade.md) 的 fast-forward 限制 |
