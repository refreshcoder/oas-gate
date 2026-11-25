# 事件与接口契约（可直接落代码）

> 设计意图见 `../docs/DESIGN.md §6`。本文件是**实现用的唯一事实来源**：字段名、类型、顺序以这里为准。
> 原则：**前端不持有业务状态**；任何「账号在干什么」都必须由事件推导。

---

## 1. 事件信封

```jsonc
{
  "v": 1,                                  // 契约版本；不兼容变更时 +1
  "seq": 10231,                             // 单调递增，按 account 独立计数
  "ts": "2026-11-13T21:03:11.412+08:00",    // RFC3339，带时区
  "acc": "datengu",                         // 账号 id（= config 文件名）
  "run": "r-8f21",                          // 本次运行 id；账号级事件可为 null
  "type": "task.step",                      // 见 §2
  "span": "sp-12",                          // 当前节点
  "parent": "sp-3",                         // 父节点（run → task → step）
  "data": { }                               // 类型相关，见 §2
}
```

要点：
- `seq` 由**写入方（tap）**分配，同账号内严格递增；gateway 只校验不重排。
- `span/parent` 构成树，日志面板的「上下文 ±N 行」和历史页的耗时聚合都靠它。
- 落盘 = NDJSON 一行一个；**写入要原子**（open(append) 单行、行内不换行）。
- 大对象（截图）不进事件，只带 `screen_id`。

---

## 2. 事件类型

| type | data 必填 | data 可选 | 说明 |
|---|---|---|---|
| `run.started` | `trigger: "schedule"\|"user"\|"retry"` | `rule: "Filter"\|"FIFO"\|"Priority"` | 一次运行的开始 |
| `run.finished` | `result: "ok"\|"fail"\|"abort"`, `duration_s` | `reason` | 结束；`abort` = 用户停/被杀 |
| `state.changed` | `from`, `to`, `by: "user"\|"scheduler"\|"engine"` | `reason`（人话） | 驱动整个界面状态；**唯一可信来源** |
| `task.started` | `task`（大驼峰原名）, `plan_next_run` | `priority` | 时间轴块开始 |
| `task.finished` | `task`, `result: "ok"\|"fail"\|"skip"\|"abort"`, `duration_s` | `why`（失败/跳过原因） | 时间轴块结束 |
| `task.step` | `step`, `progress` (0–1) | `eta_s` | 「现在在做什么」；**降频提交** |
| `schedule.changed` | `running`, `pending[]`, `waiting[]`（元素 `{name, next_run}`） | — | 结构复用 `Config.get_schedule_data()` |
| `log` | `level`, `text` | `file`, `line`, `logger` | 原始日志行（已结构化） |
| `screen` | `screen_id` | `task`, `step` | 截图引用，路径 `log/<date>_*.png` 或 `log/error/<ts>/` |
| `error` | `code`, `hint`, `actions[]` | `span`, `screen_id`, `retryable` | 处方卡片的数据源 |
| `config.changed` | `paths[]`, `by`, `requires_restart` | `values{}` | 配置改动；用于配置页对账 |
| `config.preset` | `name`, `keys[]` | — | 套用预设（可整体回滚） |
| `queue.changed` | `position`, `eta_s` | `holder` | 排队态（不要暴露 token/心跳） |

### `error.data.code` 枚举（首版）

| code | hint（人话） | actions |
|---|---|---|
| `EMULATOR_UNREACHABLE` | 模拟器未响应（N 次重连失败） | `reconnect` `open_emulator` `switch_device` |
| `GAME_CRASHED` | 游戏闪退 | `restart_game` `restart_emulator` |
| `UNKNOWN_SCREEN` | 卡在不认识的界面 | `view_screenshot` `skip` `rescan` |
| `RESOURCE_EMPTY` | 体力/门票用完 | `stop_today` `switch_routine` |
| `ACTIVITY_ENDED` | 活动已结束 | `disable_task` `edit_routine` |
| `NETWORK` | 网络异常 | `retry` `later` |
| `CONFIG_INVALID` | 配置不合法（带 `paths[]`） | `open_config` `use_recommended` |
| `MANUAL_STOP` | 你手动停的 | `resume` |

> `actions[]` 是字符串枚举，gateway 的 `POST /api/accounts/{id}/actions/{act}` 消费。

---

## 3. NDJSON 样例

```jsonl
{"v":1,"seq":1,"ts":"2026-11-13T12:58:03.101+08:00","acc":"datengu","run":"r-8f21","type":"run.started","data":{"trigger":"schedule","rule":"Filter"}}
{"v":1,"seq":2,"ts":"2026-11-13T12:58:03.104+08:00","acc":"datengu","run":"r-8f21","type":"state.changed","span":"sp-1","data":{"from":"IDLE","to":"PREPARING","by":"scheduler","reason":"到达计划时间 13:00"}}
{"v":1,"seq":3,"ts":"2026-11-13T12:58:40.220+08:00","acc":"datengu","run":"r-8f21","type":"state.changed","span":"sp-1","data":{"from":"PREPARING","to":"RUNNING","by":"engine","reason":"模拟器就绪"}}
{"v":1,"seq":4,"ts":"2026-11-13T13:00:01.500+08:00","acc":"datengu","run":"r-8f21","type":"task.started","span":"sp-3","parent":"sp-1","data":{"task":"Orochi","plan_next_run":"2026-11-13T13:00:00"}}
{"v":1,"seq":5,"ts":"2026-11-13T13:24:02.010+08:00","acc":"datengu","run":"r-8f21","type":"task.step","span":"sp-12","parent":"sp-3","data":{"step":"Round 37 / 50 战斗结算","progress":0.62}}
{"v":1,"seq":6,"ts":"2026-11-13T13:24:03.900+08:00","acc":"datengu","run":"r-8f21","type":"log","span":"sp-12","data":{"level":"info","text":"体力 -6，剩余 412","file":"orochi.py","line":188}}
{"v":1,"seq":7,"ts":"2026-11-13T15:10:12.000+08:00","acc":"datengu","run":"r-8f21","type":"task.finished","span":"sp-3","data":{"task":"Orochi","result":"ok","duration_s":7811}}
{"v":1,"seq":8,"ts":"2026-11-13T13:18:55.000+08:00","acc":"xiaoB","run":"r-91ab","type":"error","span":"sp-9","data":{"code":"EMULATOR_UNREACHABLE","hint":"连续 3 次重连失败（最后响应 13:12:40）","actions":["reconnect","skip","view_screenshot"],"retryable":true}}
```

---

## 4. WebSocket：`/api/stream`

**握手**
1. 客户端连上 → 立即发 `{"type":"hello","v":1,"client":"10.0.3"}`。
2. 服务端回 `{"type":"snapshot", ...}`（见下）。
3. 之后持续推 `{"type":"event","event":{...}}`。
4. 客户端可随时发 `{"type":"resync","since":{ "datengu": 10231, "xiaoB": 44 }}`。

**snapshot 载荷**
```jsonc
{
  "type": "snapshot",
  "v": 1,
  "server_time": "2026-11-13T13:24:10+08:00",
  "accounts": [ { "id":"datengu","name":"大天狗","state":"RUNNING","run":"r-8f21",
                  "current":{...},"schedule":{...},"queue":[...],"last_seq":10231 } ],
  "events": { "datengu": [ /* 最近 200 条 */ ] },
  "capabilities": ["actions","config_write","screenshot"]
}
```

**规则**
- 断线重连：带 `last_seq` 续传；缺口过大（>2000）则重发 snapshot。
- 服务端每 15s 发 `{"type":"ping"}`，45s 无 `pong` 断开。
- 只读降级：`capabilities` 不含 `config_write` 时，前端**必须**把写操作置灰（对应 UI-SPEC §6.2 断线态）。
- 顺序保证：同账号内 `seq` 单调，客户端检测到跳号即 `resync`。

---

## 5. REST

> 统一前缀 `/api`，JSON，`200` 成功、`4xx` 语义错误（带 `{code, message, hint}`）、`5xx` 内部错误。

| 方法 | 路径 | 请求要点 | 响应要点 |
|---|---|---|---|
| GET | `/accounts` | — | `[{id,name,emu,state,current,schedule,stats,last_seq}]` |
| POST | `/accounts` | `{name, emulator:{kind,serial}, routine_id}` | `{id}`；同时广播 `account.created` |
| PATCH | `/accounts/{id}` | `{name?}` | 改名 |
| DELETE | `/accounts/{id}` | `?force=true` | 运行中需 force，且会先 stop |
| POST | `/accounts/{id}/runs` | `{trigger:"user"}`（幂等键见 §6） | `202 {run_id}` 或 `409 {code:"ALREADY_RUNNING"}` |
| DELETE | `/accounts/{id}/runs/current` | — | `202`；随后必有 `state.changed → IDLE` |
| POST | `/accounts/{id}/actions/{act}` | `act ∈ error.actions[]`；`{span?}` | `202 {accepted:true}` |
| PUT | `/accounts/{id}/config` | `{values:{ "Orochi.Fleet": 2 }, base_rev}` | `{applied[], requires_restart[], rev}`；`409` = 版本冲突 |
| GET | `/accounts/{id}/config` | — | `{values, rev}` |
| GET | `/schema/tasks` | — | `FormSchema`（见 §7） |
| GET | `/schema/routines` | — | 内置方案（含预估耗时） |
| GET | `/accounts/{id}/runs` | `?from=&to=&result=` | 历史列表（分页） |
| GET | `/accounts/{id}/events` | `?since=<seq>&limit=500` | 事件数组（翻历史/补缺口） |
| GET | `/accounts/{id}/screenshot` | `?span=` | PNG（按需取，不缓存） |
| POST | `/routines` | `{yaml}` | 导入方案 |
| GET | `/notifications` | — | 需决策项（聚合后） |
| POST | `/notifications/read` | `{ids[]}` | — |

**命令语义（关键）**：`POST/DELETE` 一律 **202 + 回执 + 事件**，绝不返回"最终状态"。前端收到 `202` 后进入 loading，等 `state.changed` 落地才更新界面。

---

## 6. 幂等与冲突

- 启动/停止：客户端生成 `Idempotency-Key`（uuid），服务端保存 60s；重复请求返回同一 `run_id`。
- 配置写入：`base_rev` 乐观锁。冲突时返回 `409 {code:"REV_CONFLICT", server_values}`，前端弹「服务端已变更」并提供逐项对比（不做静默覆盖）。
- 预设套用：一次性 `PUT config`（多 key），失败整体回滚，不产生半应用状态。
- 处方动作：同一 `span` 的重试动作 10s 内去重。

---

## 7. FormSchema（schema 驱动表单的投影结果）

```jsonc
{
  "rev": 43,
  "groups": [
    {
      "id": "Orochi",
      "name": "御魂·八岐大蛇",
      "order": 10,
      "items": [
        {
          "key": "Orochi.Fleet",              // 前端提交时用这个路径
          "label": "出战阵容",
          "type": "select",                    // switch|select|number|text|time|duration|slider|team
          "value": 2,
          "options": [{"value":1,"label":"一队"},{"value":2,"label":"二队"}],
          "unit": null,
          "help": "在游戏内保存的阵容序号",
          "depends_on": {"Orochi.UsePreset": true},
          "requires_restart": false,
          "presets": {"新手推荐": 2},
          "impact": ["schedule"],              // 改了会影响哪些视图：schedule|runtime|none
          "validate": {"min":0,"max":6,"message":"0–6"}
        }
      ]
    }
  ]
}
```

来源映射：

| FormSchema 字段 | 来源 |
|---|---|
| `key/label/type/value/options` | `args.json`（已有） |
| `help/unit/presets/depends_on/requires_restart/impact` | `argument.yaml` 新增的 `x-ui` 命名空间 |
| `validate` | `args.json.validate` + pydantic 模型校验（gateway 二次校验） |
| `order` | `task.yaml` / `menu.json` 顺序 |

前端渲染器只需实现 8 个 widget + 一套 `depends_on` 求值，新任务即可零改动上线。

---

## 8. 版本化

- 事件 `v`、REST 前缀、FormSchema `rev` 三者独立演进。
- gateway 启动时读 `log/events/*` 的 `v`：低于当前版本则走迁移器（当前只有 v1，留钩子）。
- 前端 `client` 版本上报在 `hello`，服务端可据 `min_client` 拒绝过旧客户端并提供"刷新以获得更新"的可执行提示。