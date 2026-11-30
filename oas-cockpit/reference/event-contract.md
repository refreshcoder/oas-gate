# 事件与接口契约（可直接落代码）

> 设计意图见 `../docs/DESIGN.md §6`。本文件是**实现用的唯一事实来源**：字段名、类型、顺序以这里为准。
> 原则：**前端不持有业务状态**；任何「账号在干什么」都必须由事件推导。
>
> **实现状态标注**（2026-11-30 核对）：`✅ 已实现` = 代码里真的会发 / 真的可用；
> `📋 契约预留` = 此处定义了但当前实现尚未产出或未接通。早期版本把这些混在一起，
> 导致下游按契约解析时拿到空数据。现逐项对齐，改动契约时必须同步本标注。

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
  计数器持久化在 `<acc>/seq`（不是靠扫文件推断），所以清理旧 NDJSON 不会让 seq 回退。
- `span/parent` 构成树，日志面板的「上下文 ±N 行」和历史页的耗时聚合都靠它。
- 落盘 = NDJSON 一行一个；**写入要原子**（open(append) 单行、行内不换行）。
- 大对象（截图）不进事件，只带 `screen_id`。
- **留存**：NDJSON 按天+按进程轮转，gateway 每 6h 清理过期文件与 `events` 表行，
  默认 30 天（`OAS_RETENTION_DAYS` 可调，见 `../docs/DEPLOY.md §11`）。
  默认不是 TASKS.md 写的 14 天 —— 归因窗口 `LOOKBACK_DAYS=30`，14 天会静默缩短样本。
  清理只删 `*.ndjson`，永远不碰 `seq` / `.seq.lock`。

---

## 2. 事件类型

| type | 状态 | data 必填 | data 可选 | 说明 |
|---|---|---|---|---|
| `run.started` | 📋 契约预留 | `trigger: "schedule"\|"user"\|"retry"` | `rule` | 一次运行的开始；当前用 `run` 字段关联，未单独发此事件 |
| `run.finished` | 📋 契约预留 | `result`, `duration_s` | `reason` | 同上 |
| `state.changed` | ✅ | `from`, `to`, `by: "user"\|"scheduler"\|"engine"` | `reason`（人话） | 驱动整个界面状态；**唯一可信来源** |
| `task.started` | ✅ | `task`（大驼峰原名）, `plan_next_run` | `priority` | 时间轴块开始 |
| `task.finished` | ✅ | `task`, `result: "ok"\|"fail"\|"skip"\|"abort"` | `why`, `duration_s` | 时间轴块结束；引擎不给时长时 `duration_s: null` |
| `task.step` | ✅ | `step`, `progress` (0–1) | `eta_s` | 「现在在做什么」；tap 侧已降频 |
| `schedule.changed` | ✅ | `running`, `pending[]`, `waiting[]` | — | 结构复用 `Config.get_schedule_data()` |
| `log` | ✅ | `level`, `text` | `file`, `line`, `logger`, **`task`** | 原始日志行；`task` 由 tap 补（按任务分组视图依赖它，无则为「系统」组） |
| `screen` | 📋 契约预留 | `screen_id` | `task`, `step` | 截图不走事件流，走 `GET /screenshot?span=` |
| `error` | ✅ | `code`, `hint`, `actions[]` | `span`, `screen_id`, `retryable`, **`task`**, **`times`**, **`screen_dir`**, **`raw`** | 处方卡片的数据源；结构化字段优先于从中文 hint 正则抠 |
| `config.changed` | ✅ | `paths[]`, `by`, `requires_restart` | `values{}` | 配置改动 |
| `config.preset` | 📋 契约预留 | `name`, `keys[]` | — | 预设套用当前未发独立事件 |
| `queue.changed` | 📋 契约预留 | `position`, `eta_s` | `holder` | 排队态当前由 `schedule.changed` 推导 |
| `action.result` | ✅ | `action`, `ok`, `reason`, `duration_ms` | — | **gateway 合成**；处方动作 / 启停的执行回执。AI 归因靠它判定有效性 |
| `device.state` | ✅ | `kind` | `package`, `game_running` | **tap 合成**；见 §2.1 |
| `ai.decision` | ✅ | `code`, `decision` | — | **gateway 合成**；AI 托管的判定（report/auto 都发） |
| `ai.executed` | ✅ | `action`, `ok` | `reason` | **gateway 合成**；`auto` 模式下真的执行了动作 |

> ✅ 项里，`action.result` / `device.state` / `ai.decision` / `ai.executed` 是 M1 之后
> 陆续加进来的，早期契约没有；下游解析白名单要放行它们。

### 2.1 `device.state`（设备健康信号）

不是错误，是健康指标。来源是 OAS 日志里**真实存在**的信号（实测频次见括号）：

| `kind` | 触发的日志 | 其他字段 | 频次 |
|---|---|---|---|
| `package` | `[Package_name] com.xxx` | `package`, `game_running` | 93602 次游戏 / 205 次桌面 |
| `game_stopped` | `Game not running` | `game_running: false` | 53 次 |
| `black_screen` | `Received pure black screenshots ...` | — | 45040 次 |
| `adb_timeout` | `AdbTimeout` | — | 5 次 |

**节流**（tap 侧，避免故障时针刷屏把事件流灌满）：
`package` 只在值变化时发；`black_screen` / `adb_timeout` 单进程内 60s 内只发一次。

gateway 收到后聚合进 `rt["device"]`，健康面板用它输出「游戏连接」「模拟器响应」两行；
后者**只看最近 10 分钟**，历史异常不一直挂着。

### 2.2 `error.data.code` 枚举（当前实现）

| code | 现象（人话） | actions |
|---|---|---|
| `EMULATOR_UNREACHABLE` | 模拟器未响应 | `reconnect` `open_emulator` `switch_device` |
| `GAME_CRASHED` | 游戏闪退 | `restart_game` `restart_emulator` |
| `UNKNOWN_SCREEN` | 卡在不认识的界面 | `view_screenshot` `skip` `rescan` |
| `RESOURCE_EMPTY` | 体力/门票用完 | `stop_today` `switch_routine` |
| `ACTIVITY_ENDED` | 活动已结束 | `disable_task` `edit_routine` |
| `NETWORK` | 网络异常 | `retry` `later` |
| `CONFIG_INVALID` | 配置不合法 | `open_config` `use_recommended` |
| `HUMAN_TAKEOVER` | 需要人工处理（引擎主动停下） | `view_screenshot` `resume` `skip` |

> 旧版契约里的 `MANUAL_STOP` **已移除**：它和状态名 `NEEDS_HUMAN` 语义重载，
> 会让「改状态机」和「改错误码」互相牵连。现在错误码是 `HUMAN_TAKEOVER`，
> 状态机的 `to` 值仍是 `NEEDS_HUMAN`，两者解耦。
>
> `actions[]` 是字符串枚举，gateway 的 `POST /api/accounts/{aid}/actions/{act}` 消费。
> 其中 `view_screenshot` 不执行引擎操作；`resume/retry/reconnect/restart_*` 归到
> **restart**，`skip/stop_today` 归到 **stop**（见 `engine/actions.py`）。
> 当前环境没有 `process` 能力时这些按钮**置灰并说明原因，不隐藏**。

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

**握手（实际实现）**
1. 客户端连上 → 服务端**立即**发 `snapshot`（客户端不必先发 `hello`；`hello` 会被接受但忽略）。
2. 之后服务端持续推 `{"type":"event","event":{...}}`。
3. 客户端可发 `{"type":"resync","since":{...}}`，服务端回 `{"type":"pong"}` ——
   **当前不会补发缺失事件**，历史请用 REST `GET /accounts/{id}/events?since=`。

**snapshot 载荷（实际实现）**
```jsonc
{
  "type": "snapshot",
  "v": 1,
  "server_time": "2026-11-13T13:24:10+08:00",
  "accounts": [
    {
      "id": "datengu", "name": "datengu", "emu": "—",
      "state": "NEEDS_HUMAN", "last_seq": 10231,
      "current": { "task": "Orochi", "step": "等待事件", "progress": 0, "startedAt": 0 },
      "stats": { "done": 0, "ok": 0, "fail": 0, "avg": "—" },
      "schedule": [], "queue": [],
      "health": [ ["游戏连接","正常","ok"], ["模拟器响应","正常","ok"] ],
      "transitions": [ { "t":"07:52:15","from":"RUNNING","to":"NEEDS_HUMAN","by":"engine","why":"Orochi 连续失败" } ],
      "issue": {
        "code": "HUMAN_TAKEOVER", "title": "需要人工处理",
        "desc": "任务 Orochi 连续失败 3 次，引擎已主动停下……",
        "actions": ["view_screenshot","resume","skip"],
        "has_screenshot": false, "at": "2026-11-13T13:18:55.000+08:00",
        // 历史归因：样本 ≥3 次才出现，否则字段不存在
        "history_hint": { "text":"上次「继续」修好了（4/4 次）", "action":"resume",
                          "tried":4, "resolved":4, "rate":1.0 }
      }
    }
  ],
  "events": {},                  // 📋 契约预留：当前恒为空，不做 snapshot 内补历史
  "capabilities": ["config_write","screenshot","accounts_create"],
  "checks": { "process": { "ok": false, "reason": "python3 缺少 OAS 依赖：rich,cv2,pydantic" } }
}
```

> `snapshot` 与 `GET /api/accounts` **共用同一个投影函数**
> （`engine/projection.py` 的 `snapshot_account`，main.py 里只留取全局值的薄包装），
> 字段不会漂移 —— 早期版本两处各写一份，导致 `issue`/`health` 刷新后消失。
> 前端 WS snapshot 与 REST 也共用 `mergeAccount`（`web/tests/fields_test.mjs` 守住，
> 防止再出现第二套手写合并逻辑）。
> `issue.title` / `issue.desc` 由 `engine/issue_text.py` 按错误码生成中文
> 「现象 + 原因 + 影响」，**不下发裸英文**（UI-SPEC §4.2）。

**规则（实际实现）**
- 断线重连：前端自行按 `last_seq` 比对；检测到跳号发 `resync`，服务端只回 `pong`。
- 服务端**不主动发 ping**、也不按心跳断连；前端有 2s 步进的自动重连。
- 只读降级：`capabilities` 不含 `config_write` / `process` 时，前端把对应写操作
  **置灰并给出原因**，不隐藏（对应 UI-SPEC §6.2 断线态）。
- 顺序保证：同账号内 `seq` 单调；`events` 表主键 `(acc, seq)`，重复写入用
  `INSERT OR REPLACE` 幂等。
- 服务端每 15s `ping` / 45s 无 `pong` 断开：📋 契约预留，当前未实现。

---

## 5. REST

> 统一前缀 `/api`，JSON，`200` 成功、`4xx` 语义错误（带 `{code, message, hint}`）、`5xx` 内部错误。
> `—` 表示当前实现未提供的端点（契约预留，别按下表去调）。

| 方法 | 路径 | 状态 | 请求要点 | 响应要点 |
|---|---|---|---|---|
| GET | `/` | ✅ | — | 有 `web/dist` 时返回前端 HTML；否则返回含构建提示的 JSON |
| GET | `/app/` | ✅ | — | 有 `web/dist` 时静态托管；否则 `503` + 构建提示 |
| GET | `/accounts` | ✅ | — | 完整账号投影数组（见 §4，含 `issue`/`health`/`transitions`） |
| POST | `/accounts` | ✅ | `{name, emulator:{kind,serial}, routine_id}` | `{id}` |
| PATCH | `/accounts/{id}` | 📋 | `{name?}` | 改名 |
| DELETE | `/accounts/{id}` | 📋 | `?force=true` | 运行中需 force，且会先 stop |
| POST | `/accounts/{id}/runs` | ✅ | `{trigger:"user"}`（幂等键见 §6） | `202` 回执 |
| DELETE | `/accounts/{id}/runs/current` | ✅ | — | `202`；随后必有 `state.changed → IDLE` |
| POST | `/accounts/{id}/actions/{act}` | ✅ | `act ∈ error.actions[]`；`{span?}` | `202 {accepted:true}` |
| PUT | `/accounts/{id}/config` | ✅ | `{values:{...}, base_rev}` | `{applied[], requires_restart[], rev}` |
| GET | `/accounts/{id}/config` | ✅ | — | `{values, rev}` |
| GET | `/schema/tasks` | ✅ | — | `FormSchema`（见 §7） |
| GET | `/schema/routines` | ✅ | — | 内置方案（含预估耗时） |
| GET | `/accounts/{id}/runs` | ✅ | `?from=&to=&result=` | 历史列表 |
| GET | `/accounts/{id}/events` | ✅ | `?since=<seq>&limit=500` | 事件数组（翻历史/补缺口） |
| GET | `/accounts/{id}/stats` | ✅ | — | 任务级统计 |
| GET | `/accounts/{id}/screenshot` | ✅ | `?span=` | PNG（按需取，不缓存） |
| GET | `/accounts/{id}/screenshots` | ✅ | — | 可用截图列表 |
| GET | `/accounts/{id}/attribution` | ✅ | `?code=<错误码>` | `{code, best, stats, min_samples}`；见 §2 `action.result` |
| GET | `/env` | ✅ | `?refresh=1` 重探 | `{capabilities, checks}` |
| GET | `/notifications` | ✅ | — | 需决策项（聚合后，持久化） |
| POST | `/notifications/read` | ✅ | `{ids[]}` | — |
| POST | `/notifications/dismiss` | ✅ | `{ids[]}` | — |
| POST | `/routines` | 📋 | `{yaml}` | 导入方案 |

> `attribution` 的「修好了」判定不是单看 `action.result.ok`：还要求动作后
> 30 分钟内同一 `code` 不再出现；样本 <3 次时 `best` 为 `null`，前端不显示按钮。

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