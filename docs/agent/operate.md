# 日常操作（给 agent）

> 原则：先读后写；写前看 `status.sh`，写后跑 `smoke.sh` + `doctor.sh`。

## 1. 每次会话的开场

```bash
./scripts/status.sh --json
./scripts/doctor.sh --json
```

判断：

- `gateway.status == "unreachable"` → 先起 gateway；
- `oas.status != "running"` → 先修容器；
- 有账号 `state == "RUNNING"` → 重启/更新 OAS 会被拒绝。

## 2. 账号启停

```bash
# 启动
curl -s -X POST http://127.0.0.1:8765/api/accounts/LEVEL/runs
# 停止
curl -s -X DELETE http://127.0.0.1:8765/api/accounts/LEVEL/runs/current
```

容器模式：gateway 调 OAS 的 `/{账号}/start|stop`，不会在宿主机再起进程。

注意：

- 账号已经在运行会返回 409 `ALREADY_RUNNING`；
- 停止后 OAS 的调度器不会自动重新拉起该账号（可在面板点开始）。

## 3. 配置

- 读 schema：`GET /api/accounts/{aid}/schema`
- 读值：`GET /api/accounts/{aid}/config`
- 写值：`PUT /api/accounts/{aid}/config`，必须带 `base_rev`（schema 里的 rev）
  - rev 不匹配返回 **409**，说明有人（或 OASX）刚改过，重新读再写。

不要绕过 rev 强写；不要同时用 OASX 改同一字段。

## 4. 任务运行与历史

| 目标 | 接口 |
|---|---|
| 运行历史 | `GET /api/accounts/{aid}/runs?days=7` |
| 单次详情 | `GET /api/accounts/{aid}/runs/{rid}` |
| 日报 | `GET /api/report/daily?format=json` |
| 今日统计 | `GET /api/accounts/{aid}/stats?days=1` |

时间轴/详情里显示的收益来自 `RES_SNAPSHOT` 资源快照，是分钟级估算。

## 5. 日志

- 实时：`WS /api/stream`（type=log），或面板日志抽屉；
- gateway 日志：`/tmp/gateway.log`（默认启动方式）；
- OAS 日志：`docker logs oas --tail 200`；或面板「服务 → 查看日志」。

## 6. OAS 服务

只在需要重启/更新时操作，且先确认空闲：

```bash
TOKEN=$(python3 -c "import json;print(json.load(open('gateway/oas-service.json'))['token'])")
curl -s -H "X-OAS-Token: $TOKEN" http://127.0.0.1:8765/api/oas/status
curl -s -X POST -H "X-OAS-Token: $TOKEN" -H 'Content-Type: application/json' \
  -d '{"action":"restart"}' http://127.0.0.1:8765/api/oas/action
```

- 有账号 RUNNING 时返回拒绝；确实要强推才加 `"force": true`；
- 更新见 [upgrade.md](upgrade.md)。

## 7. AI 托管

- 状态：`GET /api/ai`
- 开关：`PUT /api/ai` `{"mode":"report|auto","auto_learn":true,...}`
- 未知界面自动学习：默认开；关闭后仍可在问题卡手动「学习此弹窗」；
- 默认只建议，`auto` 才会真的执行动作。

## 8. 备份

需要备份的就三样：

- OAS 代码目录（含 `config/*.json` 和 `tasks/GameUi/additional/learned/`）；
- `gateway/engine/cockpit.db`（事件/历史）；
- `gateway/ai-settings.json`、`gateway/oas-service.json`（密钥，注意 0600）。

```bash
tar czf backup-$(date +%F).tgz \
  <OAS_ROOT>/config <OAS_ROOT>/tasks/GameUi/additional/learned \
  gateway/engine/cockpit.db gateway/ai-settings.json gateway/oas-service.json
```

## 9. 写操作后的验收

```bash
./scripts/smoke.sh --json
./scripts/doctor.sh --json
```

失败就把 `errors` 原样报告，不要重试危险操作；必要时回滚（见 upgrade.md）。
