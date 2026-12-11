# 排障（给 agent）

> 先跑 `./scripts/doctor.sh --json`，按 `errors[].code` 查本文。
> 不要在没有证据的情况下重启/重装；每一步都记录命令与输出。

## 快速决策树

```
doctor 有 error？
├─ DOCKER / OAS_CONTAINER ── 容器层
├─ GATEWAY / PORT_8765 ───── gateway 进程层
├─ OAS_SERVER ────────────── 网络/桥/服务层
├─ OAS_ROOT / OAS_GIT ────── 代码层
├─ EVENT_ROOT ────────────── tap/挂载层
├─ DB / SERVICE_TOKEN ────── 数据/配置层
└─ DISK ──────────────────── 资源层
```

## 1. 环境类

### `DOCKER`

- 现象：`docker info` 失败或找不到命令；
- 处理：启动 Docker 服务 / 确认执行用户在 docker 组；不要用 rootless 猜测，先 `docker info` 看报错。

### `OAS_CONTAINER`

- 现象：`docker inspect oas` 失败或 `status != running`；
- 处理：

```bash
docker ps -a --filter name=oas
docker logs oas --tail 100
docker start oas        # 仅当确认没有任务在跑
```

- 若容器反复重启：看日志里的 Python 依赖/`server.py` 报错；不要直接删容器（会丢 bind mount 以外的状态）。

### `GATEWAY` / `PORT_8765`

- 现象：`/api/health` 连不上；端口未监听；
- 处理：

```bash
ss -ltnp | grep 8765
tail -100 /tmp/gateway.log
```

- venv 损坏：`python3 -m venv gateway/.venv && gateway/.venv/bin/pip install -r gateway/requirements.txt`；
- 启动慢：首次 30–40 秒，轮询 `/api/health` 而不是只看进程。

### `OAS_SERVER`

- 现象：gateway 在、但 OAS HTTP 连不上；
- 原因优先级：
  1. 用了 macvlan 局域网地址，宿主机不可达 → 改用内部桥地址（当前实机 `172.31.99.2:22267`）；
  2. 容器没在 `yys-gate` 网络 → `docker inspect oas` 看 Networks；
  3. OAS 进程没起来 → `docker logs`。

### `OAS_ROOT` / `OAS_GIT`

- 目录不存在 / 不是 git 仓库；
- 处理：设置 `OAS_ROOT` 到真实代码目录；确认 `config/<账号>.json` 存在；
- 工作区 dirty 只影响更新/切分支，不影响只读。

### `EVENT_ROOT`

- 现象：时间轴/日志空，`log/events` 不存在；
- 检查：
  - 容器是否挂载 `-v <OAS_ROOT>:/app/OnmyojiAutoScript`；
  - `PYTHONPATH` 是否包含 `oas-tap`，`OAS_TAP=1`；
  - 是否有 `log/events/<账号>/*.ndjson`；
- 修复后重启 OAS（面板/接口），不要手动造事件。

### `DB` / `SERVICE_TOKEN`

- `cockpit.db` 不存在：gateway 从未成功启动；先修 gateway；
- token 不存在：首次启动会生成；`cat gateway/oas-service.json`；
- 401：请求头 `X-OAS-Token` 是否与文件一致；gateway 重启后 token 不变。

### `OAS_STRAY`

- 现象：`doctor` 报「僵死 OAS 进程：仍持有账号日志但长时间无写入」；
- 含义：OAS 里还有一个脚本进程卡在日志管道（通常是 stop→start 失败留下的孤儿），
  OAS 的 `/ws/{acc}` 可能已经报 INACTIVE，但进程还活着；
- 处理：优先重启 `oas` 容器（会打断其他账号）；或进容器 `kill <pid>` 后重新启动该账号；
- 不要直接点「开始」——可能再起一个进程和孤儿抢模拟器。

### `DISK`

- 剩余 < 2GB：清理旧事件（`OAS_RETENTION_DAYS` 默认 30）或旧日志/截图；
- 不要删除 `cockpit.db` 来省空间（会丢历史）。

## 2. API 错误码

| code | 含义 | 处理 |
|---|---|---|
| `401 UNAUTHORIZED` | OAS 服务 token 不对 | 从 `gateway/oas-service.json` 重新复制 |
| `409 ALREADY_RUNNING` | 账号已在跑 | 先 `status.sh` 确认，别重复 start |
| `409 NOT_RUNNING` | 停止一个没在跑的账号 | 正常，忽略 |
| `409 START_FAILED` | OAS 拒绝启动 | 看 OAS 日志；账号配置/模拟器 |
| `502 STOP_FAILED` | OAS 停止失败 | OAS 在线？重试一次；再失败人工 |
| `404 RUN_NOT_FOUND` | 运行记录被保留期清理 | 正常，换一条记录 |
| `409` 配置写入 | `base_rev` 过期（别人改过） | 重新 `GET schema` 再写 |
| `START_FAILED`（外部模式） | OAS `/{acc}/start` 失败 | 检查账号名、OAS 日志 |
| `409 OAS_ALREADY_RUNNING` | OAS 报告账号在跑，拒绝重复 start | 等空闲或先 stop；这条就是防“stop→start 把进程搞坏” |
| `action.requested` 事件 | 谁在何时点了 start/stop/action（含 client/UA） | 用来回答“谁结束的”；以前没有落库 |

## 3. OAS 侧错误码（面板处方卡）

| code | 含义 | 建议 |
|---|---|---|
| `EMULATOR_UNREACHABLE` | 模拟器/ADB 不通 | 检查 redroid 容器、`adb devices`、序列号 |
| `GAME_CRASHED` | 游戏进程崩溃 | 先看 OAS 日志，再考虑重开游戏 |
| `UNKNOWN_SCREEN` | 卡在未知界面 | 面板「学习此弹窗」；或加 OAS closer 模板 |
| `RESOURCE_EMPTY` | 体力/门票用完 | 今天停用该任务 |
| `NETWORK` | 网络异常 | 重试；持续则查网络 |
| `HUMAN_TAKEOVER` | 需要人工 | 看截图/日志，处理后继续 |

## 4. 更新相关

- `无法快进到 origin/xxx（可能已分叉）`：不要 `git reset --hard`；先看 `git -C <OAS_ROOT> status` 和 `git log --oneline --graph`，人工合并或换分支；
- 更新后健康检查失败：服务端已自动 `git reset --hard` 回滚并重启；再跑 `doctor` 确认；
- 改了 `requirements.txt`：需要重建镜像，当前面板不做；用 compose build 或人工。

## 5. 弹窗模板学习

- 自动学习默认开；失败会在 `ui.learned` 事件里带 `error`；
- 学错了：删除 `<OAS_ROOT>/tasks/GameUi/additional/learned/learned_*.png` 和同名 `.json`，重启 OAS；
- 模板只在 1280×720 下裁剪；换分辨率需重新学。

## 6. 需要升级为人工的情况

- 需要删/重建容器、改 compose、动网络；
- 需要改 OAS 代码（不是学模板）；
- `doctor` 连续两次同 error，且修复动作无效；
- 任何会停掉正在跑的任务的操作，用户没有明确 force。
