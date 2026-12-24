# Runner 运行手册

## 默认安全状态

```text
OAS_ENABLED=0
RUNNER_ENABLED=1
RUNNER_ACTIONS_ENABLED=0
process_enabled=0
所有账号 enabled=0
```

没有人工操作时，Runner 不截图、不点击、不启动 OAS。

## 健康检查

```bash
curl http://127.0.0.1:8765/api/health
curl http://127.0.0.1:8765/api/runner/health
```

`/api/runner/health` 返回：

```text
enabled
runner_alive
process_enabled
emergency_stop
actions_enabled
heartbeat_age_s
```

Runner 进程离线时返回 503；如果 `RUNNER_ENABLED=0` 则只检查 gateway。

## 启动/停止

仅启动控制面、不启动 OAS、不执行动作：

```bash
docker compose -f deploy/single-container/docker-compose.yml up -d
```

停止容器：

```bash
docker stop oas-gate
```

不要在 `RUNNER_ACTIONS_ENABLED=0` 时尝试启用 assist 或 Playbook；API 会
返回 409 `ACTIONS_DISABLED`，账号默认 disabled。

## 急停

UI 顶部 Runner 控制台点击「急停」，或：

```bash
curl -X POST -H 'Content-Type: application/json' \
  -d '{"reason":"manual emergency stop"}' \
  http://127.0.0.1:8765/api/runner/emergency-stop
```

急停会原子地：

```text
设置 emergency_stop=1
pending/approved 审批 -> expired
requested 请求 -> cancelled
WAITING_APPROVAL 账号 -> PAUSED_SAFETY
active Playbook -> emergency_stop
```

解除急停只清全局开关，不会恢复旧审批；等待审批的账号需要安全恢复，
Playbook 需要重新启动。

```bash
curl -X POST -H 'Content-Type: application/json' -d '{}' \
  http://127.0.0.1:8765/api/runner/emergency-resume
```

## 安全暂停与恢复

未知页面、blocking 页面、设备错误、验证失败、配额超限、Playbook 失败
都会进入 `PAUSED_SAFETY`。

恢复必须确认截图和设备状态：

```bash
curl -X POST -H 'Content-Type: application/json' \
  -d '{"reason":"已检查设备截图"}' \
  http://127.0.0.1:8765/api/runner/accounts/MAVEL/safety-resume
```

安全恢复不会恢复旧审批，也不会继续旧 Playbook。

## 配置校验

容器内或开发机：

```bash
python -m runner.validate \
  --asset-root /opt/oas-gate/gateway/runner/assets \
  --oas-root /app/OnmyojiAutoScript
```

退出码非 0 表示存在：

```text
页面/动作/Playbook schema 错误
缺失模板文件
阈值/ROI 错误
Playbook 引用未 allowlist 动作
```

重复 serial 会作为 warning 输出；API 和 Runner 都会拒绝并发运行。

## 备份

```bash
python -m runner.backup \
  --db /data/cockpit.db \
  --out-dir /data/backups \
  --keep 7
```

备份使用 SQLite backup API，并执行 `PRAGMA integrity_check`；失败会删除
半成品文件。

恢复步骤：

```text
1. 停止 gateway/runner（docker stop oas-gate）
2. 备份当前 /data/cockpit.db 和 -wal/-shm 文件
3. 用选定备份替换 cockpit.db（不要保留不匹配的旧 -wal/-shm）
4. 启动容器，先检查 /api/health 和 /api/runner/health
5. 所有账号保持 DISABLED；不要直接开启动作
```

## 留存清理

默认清理：

```text
截图 7 天
事件 30 天
动作/审批 30 天
Run/步骤 30 天
每 3600 秒清理一次
```

环境变量可覆盖：

```text
RUNNER_SHOT_RETENTION_DAYS
RUNNER_EVENT_RETENTION_DAYS
RUNNER_ACTION_RETENTION_DAYS
RUNNER_RUN_RETENTION_DAYS
RUNNER_RETENTION_INTERVAL_S
```

## 鉴权与来源

当前 gateway 默认没有全局登录。Runner 控制 API 支持可选 Token：

```text
OAS_RUNNER_TOKEN=随机长字符串
```

设置后：

```text
所有 /api/runner/* 需要 X-API-Token 或 Authorization: Bearer
GET 请求也支持 ?token= 作为图片/下载链接附带方式
```

该 Token 只保护 Runner API；正式暴露前还应对整个 Gateway 增加反向代理
鉴权或访问控制。不要把 token 写入公开日志或仓库。

CORS 默认只允许同源；如需独立前端来源，显式配置：

```text
OAS_ALLOWED_ORIGINS=https://your-ui.example
```

验证重试默认关闭；如确需一次额外验证窗口：

```text
RUNNER_VERIFY_RETRY_MAX=1
```

该重试不会重复点击设备，只延长验证窗口；遇到 blocking/unknown 页面、
急停或 process 关闭时不重试。

旧 OAS 行为：

```text
OAS_ENABLED=0 时：
  /api/accounts /api/oas /api/service /api/scheduler /api/ai 的写请求返回 503
  /api/env 和前端能力列表隐藏旧 OAS 启停/配置/截图能力
  OAS server 不启动
```

## 升级/回退

```bash
./deploy/single-container/migrate.sh build
./deploy/single-container/migrate.sh cutover --yes
./deploy/single-container/migrate.sh verify
```

回退前先备份数据库，并确认旧镜像/旧数据库 schema 兼容；`runner_*`
新表是增量表，但回退到不认识这些表的版本前应先检查。

## 永不自动执行的事项

```text
不自动启动 OAS
不自动登录/重启游戏
不自动重试失败动作
不自动处理验证码/人脸/实名
不自动恢复 PAUSED_SAFETY
不自动继续 Playbook
```
