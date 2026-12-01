# OAS Cockpit · 实现进度（Gateway + 前端）

> 对应 `docs/TASKS.md` M0。本文件记录**已实现/已验证**的内容、启动方式、以及下一步。
> 截止：2026-11-24

---

## 1. 当前状态

| 模块 | 状态 | 位置 |
|---|---|---|
| 前端工程（Vite 8 + Svelte 5 + TS + Tailwind 4） | ✅ 可构建、可交互 | `../oas-cockpit-web/` |
| 前端 ↔ Gateway 实时链路（WS + REST） | ✅ 已验证 | `src/lib/events.svelte.ts` |
| Gateway（FastAPI + SQLite + WS） | ✅ 运行中 | `./gateway/` |
| Mock 事件流（模拟引擎） | ✅ 5s/批 | `gateway/main.py` |
| Tap 引擎埋点 | ✅ 零侵入（sitecustomize + PYTHONPATH） | `../oas-tap/` |
| **M1 写命令（启动/停止/处方）** | ✅ 幂等 + 202 回执 + 事件驱动 | `gateway/main.py`, `src/lib/commands.ts` |

---

## 2. 启动方式

```bash
# 1) 起 gateway（内置 mock 事件流 + 静态托管前端）
cd gateway
. .venv/bin/activate
python main.py            # http://localhost:8765

# 2) 浏览器打开
open http://localhost:8765/#/wall
```

**必须走 HTTP**（`http://localhost:8765`），不要用 `file://` 打开 `dist/index.html`：
`file://` 下浏览器禁止连接 `ws://localhost:8765`，会一直显示「离线快照」。

前端开发热更新（可选）：

```bash
cd oas-cockpit-web && npm run dev     # :5173，仍连 :8765 的 gateway
```

---

## 3. 已验证行为（无头 Chrome 实测）

| 验证项 | 结果 |
|---|---|
| 页面挂载、无 JS 异常 | ✅ |
| 账号卡「打开」→ 工作台（`#/a/datengu/overview`） | ✅ |
| 工作台 5 个标签切换 | ✅ |
| 账号墙筛选（全部 / 运行中 / 需处理） | ✅ 计数正确 |
| 全部开始 / 全部暂停 / 暂停↔开始 / 重连 / 跳过 | ✅ 改状态 + toast |
| WS 连接状态徽标（已连接 / 离线快照） | ✅ |
| 实时事件流入日志页（「引擎实时事件（来自 gateway）」） | ✅ |
| 实时 `task.step` 更新卡片进度（Round 39 → 40） | ✅ |
| 每账号独立 `current`/`stats`（非同一份数据） | ✅ |
| `seq` 重启后从 DB 续号（4965 → 4966，不跳号） | ✅ |

---

## 4. 期间修掉的关键 bug（后续别再踩）

1. **`$state` 写在 `.ts` 里导致整页白屏** —— Svelte 5 rune 只在 `.svelte` / `.svelte.ts` 里编译。原 `events.ts` 直接把 `$state(...)` 送进产物，运行时报
   `ReferenceError: $state is not defined`，**所有按钮因此毫无反应**。→ 改名 `events.svelte.ts`。
   这也解释了之前「点了没反应」的现象：不是 handler 没绑，是应用根本没挂载。
2. **uvicorn 缺 WebSocket 实现** —— `/api/stream` 直接 404。→ `pip install websockets`。
3. **`{...spread}` 写在未加引号的属性里**，Svelte 编译报错。→ 内联 handler 抽成具名函数。
4. **gateway 静态目录路径写错一层**，`/` 取不到前端。→ `parent.parent.parent`。
5. **`seq` 每次重启从 1 开始**，与 DB 已有 4937 条冲突，`last_seq` 续传必错。→ 启动时 `restore_seq()`。

---

## 5. 数据契约落地情况

按 `reference/event-contract.md` 实现了子集：

- `GET /api/accounts` → `[{id,name,emu,state,current,stats,last_seq}]` ✅
- `GET /api/accounts/{id}/events?since=&limit=` → 事件数组（读 SQLite）✅
- `WS /api/stream`：`hello` → `snapshot`（含 `last_seq`/`capabilities`）→ `event` 增量 ✅
- 客户端：`last_seq` 续传、`seq` 跳号自动 `resync`、15s `ping`/`pong`、指数退避重连（2s→10s）✅
- 离线降级：断线横幅 + 写操作 `disabled`（`stream.writable`）✅
- 事件已落 NDJSON（`gateway/events/<acc>/events.ndjson`）+ SQLite ✅

**未实现**：`POST /accounts/{id}/runs`、处方动作 REST、`PUT config`、`/schema/tasks`、通知聚合 —— 均属 M1/M2。

---

## 6. 下一步建议（按优先级）

1. **写端点接通**（M1）：`POST runs` / `DELETE runs/current` 改为真的调 gateway（现在按钮只改本地状态 + toast）。
   注意契约要求 **202 + 回执 + 等 `state.changed` 落地**，前端不能自己推断状态。
2. **Tap 埋点**：需要 OAS 本体（`refreshcoder/OnmyojiAutoScript` @ `901a632`）。4 处改动见 `docs/TASKS.md §1.1`。
   落地后把 `gateway/main.py` 的 `mock_event_loop` 换成 `engine/tap.py`（tail NDJSON），REST/WS 层无需改动。
3. **前端组件拆分**（UI-SPEC §8）：`StateChip / AccountCard / Timeline / LogStream / Prescription` 抽成独立组件，补 `<820px` 响应式与键盘快捷键。
4. **时间轴窗口外任务**：规则已写入 `docs/UI-SPEC.md §4.3` 并在 `prototype/cockpit.html` 实现（溢出计数 + 分组明细表），**Svelte 版尚未移植**。

---

## 7. 已知缺口

- 时间轴页在 Svelte 版是简化实现（色块 + 明细），未含拖拽改期与 6h/12h/18h 缩放。
- 配置页为只读展示，未接 `/schema/tasks` 与 FormSchema 渲染器。
- 向导页仅占位。
- 通知抽屉、命令面板（⌘K）、`?` 快捷键表未移植。
- mock 事件流固定只对 `datengu` 发 `task.step`/`log`，其余账号静止。


---

## 8. M1：启动/停止 + 处方动作

### 契约落地

| 端点 | 语义 |
|---|---|
| `POST /api/accounts/{id}/runs` | `202 {run_id}`；已在跑 → `409 ALREADY_RUNNING` |
| `DELETE /api/accounts/{id}/runs/current` | `202`；未在跑 → `409 NOT_RUNNING` |
| `POST /api/accounts/{id}/actions/{act}` | `202 {accepted, deduped}`；未知动作 → `400 INVALID_ACTION` |

**核心原则：命令只返回回执，绝不返回最终状态。** 前端发完命令进入 loading，
必须等 WS 的 `state.changed` 落地才更新界面。这条是 OASX「点了没反应/状态漂移」的根因治理。

gateway 自己产生的事件（用户发起的启停）与 tap 事件共用同一 `seq` 空间，落 DB 后广播。

### 幂等

- 客户端每条命令生成 `Idempotency-Key`（uuid）；
- 服务端保留 60s，重复 key 返回**同一 `run_id`** 并带 `replayed: true`；
- **幂等检查必须早于状态检查**——否则重放会撞上 `ALREADY_RUNNING` 而不是返回原回执（这个 bug 已修）。

### 处方动作

- 同一 `span + action` 10s 内去重（契约 §6）；
- 领域语义：`reconnect/retry/resume/restart_*` → `RUNNING`；`skip/stop_today` → `IDLE`。

### 前端

- 按钮不再本地改状态（之前是 `setAccounts(... state:'RUNNING')` 直接伪造，**违反契约**）；
- 改为 `commands.start/stop/action` + `pending` 映射做 per-account loading；
- 失败按错误码给人话：`ALREADY_RUNNING` → 「已在运行」，`NOT_RUNNING` → 「当前没有在运行」。

### 验证

```
gateway: python3 tests_m1.py            # 6 passed（幂等/去重/TTL）
gateway: python3 /tmp/m1_api.py         # 9 项 REST 契约全过
```

浏览器实测（dev :3999）：点「重连模拟器」→ gateway 落 `state.changed
NEEDS_HUMAN→RUNNING by user`（seq 3）→ UI 状态随之变「战斗中」。

### 已知缺口

- 命令目前只改 gateway 内的状态机，**没有真正拉起/杀掉 OAS 子进程**（M0 的 `proc.py` 未做）。
- 处方动作只做状态流转，没有真正执行重连/重启逻辑。
- 停止后 `state.changed → IDLE` 目前由 gateway 直接发，真实实现应由引擎发出。


---

## 9. 执行面 + OAS 依赖管理

### 为什么不把 OAS 当 pip 依赖

核实过上游：**OAS 没有 `setup.py` / `pyproject.toml`**，它是应用不是库。强行包装会有三个问题：

1. **依赖硬冲突**：OAS 锁 `fastapi==0.104.1` / `starlette==0.27.0` / `pydantic==2.10.0`，
   gateway 用 `fastapi==0.115.0` / `pydantic==2.9.0`。同一个 venv 装不下。
2. **Python 版本**：OAS 锁定 3.10，宿主机是 3.13。
3. **import 副作用**：`module/logger.py:59` 在 **import 时执行 `os.chdir`**，
   gateway 一旦 import OAS，工作目录就被劫持。

### 采用：git submodule + 独立运行时 + 进程边界

```
git submodule add ... vendor/oas      # 锁 commit 69b7ca1a
scripts/oas-version.txt               # 期望 commit，CI 校验
```

| 组件 | 运行时 | 通信方式 |
|---|---|---|
| gateway | 宿主 Python 3.13 | — |
| web | Node / Vite | HTTP + WS |
| OAS | Docker 内 Python 3.10 | NDJSON 文件 |

三者**不共享进程、不共享 venv、不 import 彼此**。版本升级 = 改 submodule 指针：

```bash
cd vendor/oas && git fetch && git checkout <new-commit>
cd ../.. && ./scripts/check-oas-version.sh --update
git add vendor/oas scripts/oas-version.txt
git commit -m "chore: bump OAS to <sha>"
```

### 执行面安全约束（`gateway/engine/proc.py`）

| 约束 | 做法 | 原因 |
|---|---|---|
| 不重复启动 | 启动前探活，已有进程则 409 | 两个进程会抢同一模拟器 |
| 优雅停止 | 先 `SIGTERM` → 等 10s → 才 `SIGKILL` | OAS 有 signal handler 要关 pipe/queue |
| 不留孤儿 | `start_new_session=True`，按**进程组**发信号 | 避免残留 adb 进程霸占模拟器 |
| 熔断 | 连续失败 3 次 → 冷却 120s | 防重启风暴 |
| 退出清理 | gateway `shutdown` 回调停所有子进程 | 防孤儿 |

**边界明确**：只保证「进程能起、能停、状态真实」，不碰模拟器、不碰游戏。

### 实测

| 验证 | 结果 |
|---|---|
| 启动真正拉起进程 | ✅ `python3 script.py xiaoA`（pid 出现） |
| tap 事件随子进程产出 | ✅ `task.started` + `task.step`（前往主界面） |
| gateway 投影反映真实状态 | ✅ `xiaoA PREPARING / FakeTask / 前往 主界面` |
| 停止耗时 | ✅ **121 ms**，进程优雅退出，零残留 |
| gateway 退出清理子进程 | ✅ 子进程随之被清理，无孤儿 |
| 安全约束单测 | ✅ `tests_proc.py` 7 passed |

### 启用方式

```bash
# 只在显式给 OAS_ROOT 时才接管进程（默认不接管，避免误伤）
OAS_ROOT=vendor/oas OAS_EVENT_ROOT=vendor/oas/log/events \
  gateway/.venv/bin/python gateway/main.py
```

### 待补

- `OAS_ROOT` 指向真实 OAS 时，`script.py` 需要能连上模拟器才会继续；
  本机无模拟器，故用 `/tmp/fakeoas/script.py`（长睡眠 + 打日志）验证进程链路。
- 处方动作仍未接执行面（只做状态流转）。
- `schedule.changed` 未实现，时间轴仍显示 mock 排程。


---

## 10. schedule.changed

### 怎么在零改动前提下拿到结构化调度

OAS 自己会把调度数据推给它的 GUI（`vendor/oas/script.py:332`）：

```python
if self.state_queue:
    self.state_queue.put({"schedule": self.config.get_schedule_data()})
```

`get_schedule_data()`（`module/config/config.py:244`）返回：

```python
{"running": {"name","next_run"} | {},
 "pending": [{"name","next_run"}, ...],
 "waiting": [{"name","next_run"}, ...]}
```

**这正是契约 `schedule.changed` 的 data 结构**，不用自己解析日志。

实现：`oas_tap/hooks/queue_hook.py` patch `multiprocessing.queues.Queue.put`，
从 put 的参数里认出 `{"schedule": ...}` 直接 emit。
比 patch `Script` 类更安全——只碰一个公开方法，且 `state_queue` 为 None 时
OAS 根本不调用，天然零噪音。

### 去重

`get_next_task()` 每次循环都会 put，内容常常没变。加结构指纹去重
（`running.name@next_run + pending... + waiting...`），同一指纹 1s 内不重复上报。

### 踩到的坑

**`sitecustomize` 阶段 `multiprocessing.queues` 子模块还没被导入**，
`import multiprocessing` 后访问 `multiprocessing.queues` 会 `AttributeError`，
而这个异常被 `sitecustomize` 的兜底 `except Exception: pass` 吞掉了——
表现为"hook 静默失效"。

修复：在 `queue_hook.py` 里**显式** `import multiprocessing.queues`。

### 投影

gateway `project_schedule()` 把 OAS 结构转成时间轴需要的 `[{task,s,e,st,day}]`：

| OAS 字段 | 时间轴字段 |
|---|---|
| `running` | `st: running` |
| `pending` | `st: planned` |
| `waiting` | `st: waiting` |
| `next_run` 的日期 | `day: 今天 / 明日 / MM-DD` |

OAS 只给起始时间、没有时长，暂用 30 分钟兜底（`e = s + 30min`）。

### 顺带修的一个缺陷

**WS snapshot 原来不带 schedule/current/stats**，只带 state——意味着刷新页面后
时间轴会退回 mock 数据。现在 snapshot 下发全量投影（契约 §4 本来就要求
`accounts[].current/schedule/queue` 齐全），前端也改为消费 snapshot 里的 schedule。

### 实测

```
worker 启动 → script.py put({"schedule":...})
  → tap 截获 → schedule.changed (seq 2)
  → gateway project_schedule → /api/accounts 的 schedule 3 条
  → 前端时间轴渲染：Orochi(进行中) / KekkaiUtilize(计划) / 明日任务(明日)
```

去重生效：连推 3 次（其中 2 次完全相同）→ 只产出 2 条事件。

### 待补

- `e`（结束时间）目前是 `s + 30min` 的估算，OAS 不提供真实时长。
  要准确得靠 `task.started/finished` 的时间差反推，属后续优化。
- 处方动作仍未接执行面。


---

## 11. 处方动作接执行面

### 先分清：处方动作不是都能执行

契约里的 `error.actions[]` 有十几个动作，但 **gateway 只在「重启/停止 OAS 进程」这件事上有能力**。
强行都"执行"只会变成静默改状态骗人。所以做了显式分类：

| 动作 | gateway 行为 |
|---|---|
| `reconnect` `retry` `resume` `restart_game` `restart_emulator` `open_emulator` | **重启进程**（OAS 起来后会自己重连设备/游戏） |
| `skip` `stop_today` | **停止进程** |
| `view_screenshot` `rescan` `later` | 不执行，返回"这是查看证据的动作" |
| `switch_device` `switch_routine` `edit_routine` `disable_task` `use_recommended` | 不执行，需改配置（M2） |
| `open_config` | 不执行，纯前端导航 |

不能执行时返回 `executed: false` **并给出人话原因**，而不是假装成功：

```json
{"accepted":true,"executed":false,"message":"切换设备需要修改配置，暂不支持自动执行"}
```

前端据此区分三种提示：`已执行` / `无法由后台执行（原因）` / `10 秒内已提交过，已忽略`。

### 顺带修的一个缺陷

原来 `NEEDS_HUMAN` **只能靠 tap 恰好发出 `state.changed` 才生效**。
但引擎报错时通常只打 `Request human takeover` → 产出 `error` 事件，不发 `state.changed`，
结果账号不会进需处理态，**处方卡片根本不出现**——错误白报了。

现在 gateway 收到 `error(code=NEEDS_HUMAN)` 时补一条 `state.changed`（by=engine），
保证前端仍然只依赖 `state.changed` 更新状态（不破坏单一可信来源原则）。

### 实测

| 场景 | 结果 |
|---|---|
| `reconnect` 且进程在跑 | ✅ pid 350953 → 350964，进程真的重启 |
| `skip` | ✅ 进程被停止，状态 → IDLE |
| `view_screenshot` | ✅ `executed:false` + 原因，状态不变 |
| `switch_device` | ✅ `executed:false` + 原因，状态不变 |
| 前端点「重连模拟器」 | ✅ 状态 需处理 → 战斗中 |
| 前端点「暂停/开始」 | ✅ toast 显示「停止中…/启动中…」，不做本地猜测 |

### 测试

```
gateway/tests_actions.py   6 passed   （含"契约动作全覆盖"检查——曾抓出遗漏的 use_recommended）
gateway/tests_proc.py      7 passed
gateway/tests_m1.py        6 passed
oas-tap/tests             15 cases passed
```

### 待补

- `switch_device` / `edit_routine` 等需要配置写入（M2 FormSchema）。
- ~~动作执行缺失的结果反馈~~ → 已实现，见 §12。


---

## 12. action.result：动作的结果反馈

### 问题

`202 Accepted` 只表示"受理"，不表示"做成"。用户点完「重连模拟器」后，
按钮从 `重连模拟器` 变成 `重连中…`，然后……就没有然后了。
成功失败全靠盯着状态自己猜。

### 解法：等引擎给证据再下结论

`_watch_action_result()` 在动作受理后异步观察，**以 tap 报出的事件作为就绪判据**：

```
restart 类：
  循环（最长 20s）：
    进程退出？      -> ok=false, reason="进程启动后退出（code N）"
    收到 tap 事件？  -> ok=true,  reason="引擎已就绪"（state.changed/task.started/task.step/schedule.changed）
  超时            -> ok=false, reason="20 秒内未见引擎事件"

stop 类：
  进程不在了 -> ok=true, "进程已退出"
  还在跑     -> ok=false, "进程仍在运行"
```

**关键：不能只检查进程存活。** OAS 可能在 0.5 秒内因"连不上模拟器"退出，
进程存活检查会把这种失败误判成成功。必须等真实事件。

### 踩到的坑

1. **`is_running()` 清理记录会吃掉退出码** —— 它 `pop` 掉 `ProcInfo` 后，
   `exit_code()` 就永远返回 None，导致「进程秒退」时 `action.result` 永远不发。
   修复：清理前把退出码存到 `_last_exit`，新启动时再清掉。
2. **`marked_ready` 用 `>=` 会误判** —— `started_at=0` 且 `_ready` 无记录时
   不比也会"就绪"。改为严格 `>` 并先判 key 存在。
   （这个 bug 是测试写出来才暴露的，不是运行时发现的。）

### 实测

| 场景 | 结果 |
|---|---|
| reconnect 正常 | ✅ `{ok:true, reason:"引擎已就绪", duration_ms:201}` |
| skip | ✅ `{ok:true, reason:"进程已退出", duration_ms:0}` |
| 进程秒退（exit 3） | ✅ `{ok:false, reason:"进程启动后退出（code 3）"}` |
| 前端点重连 | ✅ toast「重连成功：引擎已就绪」，按钮 loading 随之解除 |

### 前端

- 收到 202 后**保持 loading**，等 `action.result` 落地才解除；
- 按 `ok` 显示「{动作}成功：{原因}」/「{动作}失败：{原因}」；
- 25s 兜底超时，避免旧版本 gateway 不发事件时按钮一直转。

### 测试

```
gateway/tests_proc.py  10 passed  （新增 exit_code 保留 / 重启清空 / ready 标记）
gateway/tests_actions.py 6 passed
gateway/tests_m1.py      6 passed
oas-tap/tests          15 cases passed
```


---

## 13. 命令面板 / 通知抽屉 / 快捷键表

### 命令面板（UI-SPEC §2.3）

- `⌘K` / `Ctrl+K` / `/` 唤出；`↑↓` 选择、`Enter` 执行、`Esc` 关闭
- 命令是**动词开头的完整句**：`暂停 大天狗`、`打开 小号A 的日志`
- 分组：动作 / 导航 / 搜索；输入时按模糊分排序并高亮命中
- 关闭后**焦点回到原处**（记录 `document.activeElement`）
- 无命中时显示"没有匹配的命令"，不做死路

> 实现中发现并去掉了一处冗余：`动作` 组里曾有「查看 X 的日志」，与 `导航` 组的
> 「打开 X 的日志」重复。同一动作不该出现两次。

### 通知抽屉（UI-SPEC §2.2）

- 右侧抽屉，**只装需要决策的事**（进度在卡片、事件在日志）
- 以 `error` 事件的 `code` 为主键，**同账号同码 24h 内聚合为 ×N**
- 已读/未读只用左侧小圆点，不整行变色
- 一条最多 3 个动作，第一个是推荐动作（绿底）
- 动作走与处方卡片相同的 `commands.action`，处理完自动归档

实测：连续两次同码错误 → 铃铛显示 2、抽屉里合并为一条「小号B 模拟器未响应 ×2」。

### 快捷键表（UI-SPEC §2.4）

`?` 唤出，列出全部快捷键并注明"单键不抢输入焦点"的原则。

实际支持：`⌘K` `/` `?` `1`–`5` `g w` `s` `Esc`。

### 关键约束：单键不抢输入焦点

`isTypingTarget()` 判断焦点是否在 `input/textarea/select/contenteditable/role=textbox`，
输入框内一律不触发单键。实测：在日志搜索框里按 `s` **不会**触发启停。

### 顺带修掉的横向溢出

加了顶栏按钮后，**780px 宽时 body 被撑到 912px**，整页横向滚动——正是 UI-SPEC §11
点名的"弹性子项要 `min-width:0`"陷阱。

修复：

| 位置 | 处理 |
|---|---|
| `header` | `min-w-0 overflow-hidden` |
| 主体行 | `min-w-0` |
| `main` | `overflow-x-hidden` |
| 三个计数 | `< md` 隐藏（信息在账号墙上有） |
| 引擎徽标 | `< lg` 隐藏 |
| `⌘K` 键帽 | `< sm` 隐藏 |

修复后 780 / 1100 / 1400px 三档均无横向溢出。

### 浮层互斥

三个浮层（命令面板 / 通知 / 快捷键表）同时只留一个——否则会叠在一起
（截图验证时发现命令面板和通知抽屉重叠了）。

### 测试

```
web/tests/run.sh     3 组全过（timeline / points / keys+notif，共 60+ 断言）
浏览器实测           8 项快捷键与浮层行为全过，无 JS 异常
```

前端测试已从 `/tmp` 固化到 `web/tests/`，带 `run.sh`。


---

## 14. M2：schema 驱动配置

> **⚠️ 本节的 args.json 方案已废弃（2026-12-01）。**
>
> 根因：`argument.yaml` / `task.yaml` / `args.json` 还停在**旧任务集**
> （GemsFarming / Sos / Event2 / Raid / Coalition / MaritimeEscort …），
> 而真实 ConfigModel 是 orochi / kekkai_utilize / daily_trifles …。两套命名几乎不重叠：
> 实测 1258 个 key 里只有 **7 个**能对上真实配置，所以那个页面显示的是幽灵任务的默认值，
> 改完也写不到任何地方。
>
> 现在改为直接读 OAS 的活模型：`GET /script_menu` + `GET /{acc}/{task}/args`
> （字段、当前值、枚举一次拿全），写入走 `PUT /{acc}/{task}/{group}/{arg}/value`，
> 中文标签取 `module/config/i18n/zh_CN.xml`。key 就是 `任务.分组.字段`，
> 同时也是配置文件的 JSON 路径 —— 不再有任何改名表。下面保留的是旧方案的记录。

### 数据源：读 OAS 的构建产物，不重写解析

`module/config/argument/args.json` 是 OAS 自己生成的产物（57 组 / 1200+ 字段原值）。
重新解析 `argument.yaml` 必然与上游漂移，所以 gateway 只做**投影**：

```
args.json  ──project──▶  FormSchema { rev, groups[] }
```

真实结构是**三层**（这点踩过）：

```json
{ "<任务组>": { "<子组>": { "<字段>": { "type","value","option","display","validate" } } } }
```

初版按两层解析，结果 0 组 0 字段。修正后得到 **174 组 / 770 字段**。

### 类型归一化

OAS 的 7 种原始类型 → 契约的 5 种 widget：

| OAS | FormSchema | 说明 |
|---|---|---|
| `checkbox` | `switch` | |
| `select` | `select` | option 已内联在 args.json（394 个里只有 12 个是引用形式） |
| `input` + 数字值 | `number` | 按 value 的类型推断 |
| `input` + 字符串 | `text` | |
| `datetime` | `time` | `YYYY-MM-DD HH:MM:SS` |
| `textarea` | `text` | |
| `storage` / `lock` / `Command` | 不渲染 | 调度器内部量，显示无意义 |

`display: disabled` → 置灰不让改；`display: hide` → 不渲染。

### REST

| 端点 | 语义 |
|---|---|
| `GET /api/accounts/{id}/schema` | FormSchema：字段 + 当前值 + 中文标签（来自 OAS 活模型，不缓存） |
| ~~`GET /api/schema/tasks`~~ | 已删除：数据源是旧任务集的 args.json |
| `GET /api/accounts/{id}/config` | `{values, rev, exists}`（原始配置 JSON） |
| `PUT /api/accounts/{id}/config` | `{values, base_rev}`；冲突 → `409 REV_CONFLICT` + `server_values` |

写入规则：
- 未知 key → 进 `rejected`，不落盘
- 数字字段收到非数字 → 拒绝
- **全部被拒时不写文件**（否则白白改 rev，让别的写入者误判冲突——这个 bug 修过）
- 写回时按 key 路径重建**嵌套结构**，与 OAS 配置文件格式一致

### 前端

- 通用渲染器 `ConfigRow.svelte`：5 种 widget，**依赖不满足时置灰而非隐藏**（UI-SPEC §4.5）
- 就地校验：红字说明，不阻塞其他参数编辑
- 搜索：命中即临时展开所有相关分组并标记「命中 N」
- 预设：一键套用，可整体撤销（恢复 baseline）
- 批次条：sticky 底部，显示「待保存 N 项 · M 项需重启」
- 原始 JSON：只读展示

### 实测

| 项 | 结果 |
|---|---|
| schema 加载 | 174 组 / 770 字段，首组「调度」 |
| 改 switch → 批次条 | ✅「待保存 1 项」 |
| 搜索 `Emulator` | ✅ 命中 2 组 |
| 保存 | ✅「已保存 1 项」，写入 `config/datengu.json` 且前缀为 `{"Scheduler":{"Enable":true}}` |
| 旧 rev 再写 | ✅ `409 REV_CONFLICT` + `server_values` |
| 全部非法 | ✅ 不创建文件 |

### 抓到的一个真实数据问题

校验误报 **12 项全红**，导致保存被卡死。查下来是上游数据：

```yaml
# argument.yaml:119
Event:
  value: campaign_main
  option: [ campaign_main ]
```

`Event.Campaign.Event` 的 value 与 option 由 override 注入，**默认值本身不在选项列表里**。
校验规则改为：**原值放行**，只拦用户改出来的非法值。否则上游一行数据就能让整页不可保存。

### 测试

```
gateway/tests_schema.py   8 passed（真实 args.json 驱动）
web/tests/form_test.mjs   26 断言全过
全部回归：schema 8 / actions 6 / proc 10 / m1 6 / parser 15 / web 5 组
```

### 待补

- ~~requires_restart / 预设无数据源~~ → 已用方案 B 解决，见 §15
- ~~配置写入后未通知 OAS 热加载~~ → 已实现，见 §17
- ~~批次条无"立即重启"按钮~~ → 已补，见 §16


---

## 15. x-ui 覆盖表（方案 B：不改 OAS 源码）

### 为什么需要它

`args.json` 只含机械信息（`type/value/option/display`），**不含给人看的语义**：
`help / unit / depends_on / requires_restart / presets / impact`。

原始设计（`event-contract.md §7`）是把这些写进 `argument.yaml` 的 `x-ui` 命名空间，
但那需要改 OAS 源码。

三个方案对比后选 **B（本地覆盖表）**：

| 方案 | 改 OAS | 优点 | 缺点 |
|---|---|---|---|
| A. 上游提 PR | 是 | 全社区受益 | 要等合并，可能被拒 |
| **B. 本地覆盖表** | **否** | 立刻可用，零侵入 | 与上游版本需人工同步 |
| C. submodule patch | 是 | 立刻生效 | 每次升级要重新 rebase |

选 B 的额外理由：**先验证出"哪些字段真的需要标注"**，将来带实证去提 PR 才有说服力。

### 形态

`gateway/ui-overrides.json`（放 gateway 侧，不进 OAS 仓库）：

```json
{
  "Alas.Optimization.CombatScreenshotInterval": {
    "help": "战斗中截图间隔。改小更灵敏但更吃 CPU",
    "unit": "秒",
    "requires_restart": true,
    "impact": ["runtime"],
    "presets": { "省电": 2.0, "极限": 0.6 },
    "validate": { "min": 0.1, "max": 5, "message": "0.1–5 秒" }
  }
}
```

- 字段路径即 FormSchema 的 `key`
- `validate` 与 args.json 已有的**合并**而非替换
- 覆盖表 mtime 参与 `rev`，改了会自动让缓存失效
- 只写**能确定**的语义，拿不准就不写

首版覆盖 14 个字段：模拟器（截图/触控/ADB 地址/包名）、性能（截图间隔 2 个）、
调度（总开关/下次运行）、任务平衡（开关/金币上限）、错误处理。

### 关键测试：覆盖表不能静默失效

OAS 升级后字段改名，覆盖会**静默消失**——界面上看不出差别，但「需重启」提示就没了。

```python
def test_ui_overrides_all_resolve():
    missing = [k for k in ui if k not in keys]
    assert not missing
```

这条测试写完立刻抓到两个我自己写错的 key：
`TaskBalancer.Enable`（真实路径是 `EventGeneral.TaskBalancer.Enable`）和
`Alas.Error.SchedulerError`（根本不存在）。

### requires_restart 的语义

**重启任务进程**（`script.py`）后生效，不是重启整个引擎。

### 实测

| 项 | 结果 |
|---|---|
| schema 加载 | `ui_overrides: 14` |
| 需重启字段 | 7 个 |
| 预设 | 省电 / 极限 各覆盖 2 个字段 |
| 界面 help 文案 | ✅「总开关。关闭后所有任务都不再执行」显示在字段下方 |
| 需重启徽章 | ✅ 7 个 |
| 改值 → 批次条 | ✅「待保存 1 项 · 1 项需重启后生效」 |
| 套预设 | ✅ 按钮出现，点击后 2 项进批次条 |

### 维护

OAS 升级后跑 `scripts/check-oas-version.sh` 提示版本变化，
再跑 `gateway/tests_schema.py`——若覆盖表有失效 key 会直接失败。


---

## 16. 需重启批次条（完整）

### 关键认知：「已保存」≠「已生效」

初版有个设计缺陷：保存成功后 `baseline = {...values}`，`pending` 立刻清空，
**批次条随之消失**——用户以为改完了，实际引擎还在跑旧值。

这正是 UI-SPEC §4.5 说的「防『改了半天忘了生效』的关键」。

改成三个状态：

| 状态 | 表现 | 触发 |
|---|---|---|
| 编辑中 | 「待保存 N 项 · M 项需重启」 [放弃][保存] | 有未保存改动 |
| **已保存待生效** | 「✓ 已保存 N 项，需重启任务后生效（字段名）」 [撤销][稍后][立即重启] | 保存完成且有 requires_restart 项 |
| 折叠 | 「N 项改动等待重启后生效（点击展开）」 [立即重启] | 点「稍后」 |

### 「稍后」不清空

按 UI-SPEC 要求，稍后只是**折叠**，切账号回来还在，直到处理或撤销。
数据存在组件状态里，不随折叠丢弃。

### 立即重启

走与处方动作相同的通道（`POST /actions/reconnect`）：
- 202 只是受理，界面提示「已提交重启，等待引擎确认…」
- 真正的成败由 `action.result` 事件确认（§12）
- 复用已有路径，不新增接口

### 撤销

把配置**写回生效中的旧值**（保存前快照的 `savedValues`），
然后用返回的新 rev 更新，批次条清空。

### 顺带修的 UI 问题

toast 原本停在 `bottom-6`，正好**盖住 sticky 批次条**。
截图确认后抬到 `bottom-[60px]`。

### 实测（无头 Chrome）

```
1) 编辑态批次条:      待保存 1 项 · 1 项需重启后生效
2) 保存后批次条保留:  true          ← 这是本次修的核心
3) 三个按钮:          撤销,稍后,立即重启
4) 稍后折叠:          true（不清空）
5) 撤销:              已撤销 1 项待生效改动，批次条消失
```

截图确认批次条显示「✓ 已保存 1 项，需重启任务后生效（CombatScreenshotInterval）」
——括号里给出**具体字段名**，用户知道是哪一项没生效。

### 测试

```
web/tests/restart_test.mjs   14 断言（promote / merge / undo / summary）
全部回归：web 6 组 + gateway schema 13 / actions 6 / proc 10 / m1 6
```


---

## 17. 配置热加载

### 为什么不能自己写 json

OAS 的 `ConfigModel.script_set_arg()`（`config_model.py:361`）在设参后调用 `self.save()`，
由 OAS 自己的文件监听触发重载。绕过它直接改 `config/*.json` 有三个后果：

1. 运行中的引擎**感知不到**（持有自己的内存副本）
2. OAS 的 pydantic 校验被跳过
3. 引擎下次自己 save 时会把改动**覆盖掉**

### 正确路径：先走 OAS 接口，失败再降级

```
PUT /api/script/{script}/{task}/{group}/{argument}/value?types=&value=
```

**key 映射是这里的关键，一开始做错了**：

| FormSchema key | OAS 路径 | 依据 |
|---|---|---|
| `Alas.Optimization.CombatScreenshotInterval` | `script/optimization/combat_screenshot_interval` | `screenshot.py:159` `config.script.optimization.x` |
| `Alas.Emulator.Serial` | `script/emulator/serial` | 同上，`Alas` = script 段 |
| `Main.Campaign.Event` | `main/campaign/event` | 三段直通 |
| `Scheduler.NextRun` | `scheduler/scheduler/next_run` | 两段：group 与 task 同名 |

初版把 key 的前两段当 `task/group`，得出
`datengu/Optimization/Alas/...`（**顺序反了**）。
查源码 `module/device/screenshot.py:159` 才确认 `Alas` 是 `script` 段。

`_convert_underscore()` 与 OAS 的 `convert_to_underscore()` 逐字符同规则
（测试覆盖 `Fleet1 -> fleet_1`）。

### 降级

OAS 不可达时自动降级为**直接写文件**，返回里明确标注：

```json
{"hotloaded": false, "hotload": {"Alas.Optimization.X": "fallback: 连不上 OAS：..."}}
```

前端 toast 相应区分三种情况：

- 有需重启项 → 「已保存 N 项，其中 M 项需重启任务后生效」
- 热加载成功 → 「已保存 N 项，已通知引擎热加载」
- 降级 → 「已保存 N 项（引擎未连接，需重启后生效）」

### 实测

| 场景 | 结果 |
|---|---|
| 假 OAS server 在线 | ✅ 路径 `/api/script/datengu/script/optimization/combat_screenshot_interval/value?types=number&value=1.5` |
| OAS 不可达 | ✅ `hotloaded:false` + 原因，文件正常写入 |

```
gateway/tests_hotload.py   8 passed
```

---

## 18. 历史页接真实数据

### 数据来源

从 `events` 表把 `task.started` / `task.finished` **配对**成运行记录，
不是 mock：

```
GET /api/accounts/{id}/runs?days=&result=
GET /api/accounts/{id}/stats?days=
```

`stats` 返回按任务聚合的 `{ok, fail, skip, abort, total, success_rate, avg_duration_s}`。

### 验证用的是真实日志

本机没有真实跑量，用回放把一份真实日志（约 35 次运行）写进 DB，
得到的分布与 OAS 实际表现一致：

```
Restart        ok 1  fail 9  成功率 10%   平均 11m13s
KekkaiUtilize  ok 5  fail 3  成功率 63%
RealmRaid      ok 3  fail 0  成功率 100%  平均 4m06s
```

Restart 最容易失败 —— 这符合对 OAS 的认知，说明配对与判定逻辑没跑偏。

### 前端

- 近 7/14/30 天切换
- 三色成功率条（绿成功/红失败/琥珀跳过）+ 成功率 + 平均耗时 + 次数
- 运行记录流水，可按 全部/成功/失败 过滤
- 导出周报 CSV（带 BOM，Excel 直接打开不乱码）

### 实测

浏览器确认：「共 35 次运行」、任务排行与 API 一致、流水可按失败过滤、导出按钮存在、无 JS 异常。


---

## 19. AI 托管

> 开启后：「出现 OAS 无法自恢复的错误时，由 AI 判定情况并做调整」

### 用户确认的四条约束

| 决策 | 选择 | 实现 |
|---|---|---|
| AI 能做什么 | **只能从现成动作里选** | 输出必须是该 error 的 `actions[]` ∩ 可执行动作，否则丢弃 |
| 触发条件 | **OAS 自恢复失败后** | 同账号同码 10 分钟内 ≥2 次才算 |
| 失败兜底 | **退回需人工处理** | 超时/超额度/给不出合法动作 → `state.changed by=ai → NEEDS_HUMAN` |
| 额度 | **限额 + 默认只报告** | 每账号每日 20 次、单次 30s、`AI_MODE=report` 为默认 |

### 配置

```bash
export AI_API_KEY=sk-...            # 必需，否则功能整体关闭
export AI_MODE=report               # report(默认，只建议) | auto(自动执行)
export AI_MODEL=deepseek-chat
export AI_BASE_URL=https://api.deepseek.com
export AI_DAILY_LIMIT=20
```

### 安全设计（最关键的部分）

**1. 动作白名单来自数据，不来自模型**

```
允许动作 = error事件里的 actions[] ∩ PROCESS_ACTIONS
```

模型说 `nuke_everything` → 拒绝；说 `reconnect` 但该错误只有 `[resume, skip]` → 也拒绝。
实测三种异常输出全部正确拒绝：

```
invent  -> error: 动作不在允许列表：nuke_everything
decline -> error: model_declined
prose   -> error: 输出不是 JSON：我建议你手动看一下
```

**2. AI 有决策权，无执行权**

`ai_ops` 只返回 `Decision`，不持有任何执行能力。执行由 `main.py` 在通过额度与权限
检查后发起，且**复用人工点击的同一条路径** `run_action()`，行为完全一致。

**3. 默认只报告**

`mode=report` 只发 `ai.decision` 事件，不改任何状态。实测：建议 `resume`，
但账号仍是 `NEEDS_HUMAN`。

### 事件

```json
{"type": "ai.decision", "data": {"action":"resume","reason":"...","confidence":0.85,
                                 "ok":true,"error":"","mode":"report","code":"NEEDS_HUMAN","repeat":2}}
{"type": "ai.executed", "data": {"action":"resume","result":{...}}}
```

前端概览页显示紫色「AI 托管」卡片：模式标签、建议动作、置信度、理由。

### 踩到的两个坑

1. **`ACTIONS_DEDUP` 把 AI 动作当重复挡掉** —— 初版 span 固定为 `"ai"`，
   10 秒内第二次就被去重（`deduped: true`）。改成 `ai:{acc}:{code}:{ts}`，
   AI 的每次决策是一次独立尝试。
2. **`Needs_HUMAN` 的允许动作不含 `reconnect`** —— 第一次测试用了错误的错误码，
   被安全检查正确拒绝。这说明白名单是按错误码收紧的，不是全局放开。

### 实测链路（auto 模式）

```
error(NEEDS_HUMAN) -> repeat 达 2 -> 触发 AI
  -> ai.decision  {action: resume, confidence: 0.85}
  -> ai.executed  {executed: true, pid 439396}
  -> state.changed NEEDS_HUMAN -> RUNNING
  -> action.result {ok:false, reason:"进程启动后退出（code 1）"}   ← 测试桩导致
  -> state.changed -> NEEDS_HUMAN  （失败不卡在错误状态）
```

### 测试

```
gateway/tests_ai.py   21 passed
  - 10 项解析安全性（非法动作/散文/markdown/置信度夹取）
  - 6 项触发条件（阈值/冷却/额度/无 key）
  - 3 项允许动作集合
```

### 待补

- ~~AI 看不到截图~~ → 已实现，见 §20
- 没有「AI 历史处理方式」的复用（UI-SPEC §10 提的第 4 个动作）
- 额度按进程内记忆，gateway 重启会清零（更保守，可接受）


---

## 20. 让 AI 看到截图

### 前提：不破坏「截图不进事件流」

契约 `event-contract.md §1`：**大对象（截图）不进事件，只带 `screen_id`**。

本次没有破例：
- 事件里只多了一个**路径字符串** `screen_dir`
- 图片由 gateway **按需读取、用完即弃**，不入库、不广播、不进 snapshot

### 数据从哪来

OAS 报错时会把最近 60 张截图存到 `log/error/<时间戳>/`（`script.py:101-121`），
并在日志里打两行：

```
保存详细错误的日志和截图到路径:
/app/OnmyojiAutoScript/log/error/1794326426183
```

tap 在 hook 层捕获这两行（**标记行 + 下一行路径**，所以需要状态而不是纯函数），
把目录挂到随后的 `error` 事件上。零改动 OAS。

### 容器路径映射（关键坑）

OAS 在 Docker 里跑时打的是**容器内路径**：

```
/app/OnmyojiAutoScript/log/error/1794326426183
```

`resolve_path()` 按三种情况解析，任何一步找不到就返回 None，绝不抛异常：

| 输入形态 | 处理 |
|---|---|
| 以容器根开头 | 换成宿主 `OAS_ROOT` 再查 |
| 本来就是宿主绝对路径 | 直接查 |
| 相对路径 | 相对 `OAS_ROOT` 查 |

容器根可用 `OAS_CONTAINER_ROOT` 覆盖（默认 `/app/OnmyojiAutoScript`）。

### 挑哪几张

OAS 一次存 60 张，全发既贵又没必要。`pick_images()` 取**最后 3 张**
（按文件名时间戳排序，最后几张才是出错那一刻），并跳过 >3MB 的。

### 多模态消息

有图时 user content 用标准 OpenAI 多模态格式：

```json
{"role":"user","content":[
  {"type":"text","text":"...可选动作：resume, skip"},
  {"type":"image_url","image_url":{"url":"data:image/png;base64,..."}}
]}
```

无图时保持纯字符串（兼容只支持文本的端点）。

### 降级：模型不支持视觉怎么办

**带图调用失败时自动重试一次纯文本**。实测：

```
IMAGE  ← 200 拒了（400 this model does not support image input）
TEXT   ← 自动重试，成功给出 resume
```

日志里能看到 IMAGE→TEXT 的调用序列，最终 `ok: true`。

### 实测

| 项 | 结果 |
|---|---|
| tap 捕获路径 | ✅ `screen_dir` 挂到 error 事件 |
| 容器路径 → 宿主 | ✅ `/app/OnmyojiAutoScript/...` 解析到真实目录 |
| 图片送达模型 | ✅ `images: 3`，content 为 1 text + 3 image 块 |
| 模型拒绝图片 | ✅ 自动降级纯文本，仍成功决策 |
| UI | ✅ AI 卡片显示「· 截图 3 张」 |

### 测试

```
gateway/tests_screens.py  13 passed
  - 4 项路径映射（容器/宿主/相对/缺失）
  - 3 项挑选（取尾部/空目录/跳过超大）
  - 2 项编码与端到端
  - 3 项多模态消息格式
  - 1 项永不抛异常
```

### 成本提示

带图后单次 token 显著增加（一张 1280×720 PNG base64 后约 1–2MB）。
**已改为「按需带图」**，见 §21 —— 纯文本能解决的绝大多数情况完全不产生图片成本。


---

## 21. 按需带图（两轮决策）

> 用户要求：**不要默认就带图，只在单凭文本信息无法处理时再拉出图片**

### 为什么不能只靠「低置信度」

最直白的做法是"置信度低于阈值就看图"。但**低置信度多半意味着模型不确定该选
哪个动作，而不是缺画面信息**——贸然带图会让成本翻倍却帮不上忙。

所以用**三条硬判据**，任一成立才进第二轮：

| 判据 | 说明 |
|---|---|
| 模型主动请求 | prompt 要求：仅凭文本无法判断时置 `need_image: true` 且 action 为 null |
| 错误码天生需要画面 | `UNKNOWN_SCREEN`（"卡在不认识的界面"）不看画面没法判断 |
| 文本线索缺失 | `hint` 为空**且**最近日志无内容 |
| 文本自述识别困难 | 含"未知界面 / 无法识别 / OCR 识别失败"等 |

### 流程

```
第一轮（纯文本，永远执行）
   ├─ 文本足够 → 直接用结论，**图片路径都没被触碰**
   └─ 需要图   → 惰性调用 images_provider() 读盘+编码
                  └─ 第二轮（带图）
                       ├─ 成功 → 用第二轮结论
                       ├─ 失败 → 退回第一轮结论（不判整体失败）
                       └─ 无可用图 → 退回第一轮结论
```

`images_provider` 是**惰性可调用**：文本足够时根本不读盘、不编码、不发大包。
实测确认「文本足够」时调用序列只有一次 `TEXT`，且 `images: 0`。

### 实测

| 场景 | 调用序列 | 结果 |
|---|---|---|
| 文本足够（NETWORK + 明确 hint） | `TEXT` | `stage: text, images: 0, action: retry` |
| 模型要图（NEEDS_HUMAN） | `TEXT` → `IMAGE` | `stage: vision, images: 3, action: skip` |
| 模型没要图但 UNKNOWN_SCREEN | `TEXT` → `IMAGE` | 进第二轮 |
| 需要图但无截图 | `TEXT` | 退回文本结论 |
| 第二轮调用失败 | `TEXT` → 失败 | 退回第一轮结论 |

### 顺带修的一个数据问题

`NEEDS_HUMAN` 的 `actions[]` 原本只有 `["view_screenshot", "resume"]`，
连 "放弃本次任务" 都做不了。补成 `["view_screenshot", "resume", "skip"]`。

这个问题是 AI 建议 `skip` 被白名单拒绝才暴露的——**AI 的建议范围受数据质量制约**，
白名单太窄会让 AI 有力使不出。

### 测试

```
gateway/tests_vision.py  11 passed
  - 5 项判据（文本足够/模型请求/UNKNOWN_SCREEN/无线索/识别困难）
  - 5 项两轮流程（惰性、第二轮失败退回、无图退回）
  - 1 项 need_image 解析
```


---

## 22. 修正：`script.py` 不能直接用来启动指定账号（重要）

### 问题

`gateway/engine/proc.py` 原本这样启动脚本：

```python
subprocess.Popen([python, "script.py", account], ...)
```

但 `vendor/oas/script.py` 的入口是**硬编码**的：

```python
if __name__ == "__main__":
    ensure_ocr_server_started()
    script = Script("oas1")     # ← 写死 oas1，命令行参数完全被忽略
    script.loop()
```

后果：
- `python script.py xiaoB` 实际跑的是 **oas1**
- 我们的 `OAS_ACCOUNT=xiaoB` 环境变量还会把日志**标成 xiaoB**
- → **事件被挂到错误的账号下**，而且看起来一切正常

这是最危险的一类 bug：不报错、有产出、但数据是错的。

### 修正

改用 OAS 自己的子进程入口（`module/server/script_process.py:123`）：

```python
def func(config: str, state_queue, log_pipe_in) -> None:
```

新增 `gateway/engine/oas_runner.py`，在 OAS 根目录内以正确账号调用它：

```bash
python3 /path/to/gateway/engine/oas_runner.py <config_name>
```

三个必须处理的细节：

1. **`sys.path`**：runner 在 `gateway/engine/` 下，`sys.path[0]` 不是 OAS 根，
   必须显式把 `cwd`（OAS 根）插到最前，否则 `import module.xxx` 失败。
2. **`state_queue` / `log_pipe_in` 不能传 None**：`func` 内部会调用
   `log_pipe_in.send()`、`log_pipe_in.close()`、`state_queue.put()`，
   传 None 会直接崩。造真实但没人读的 Pipe/Queue 即可。
3. **不改 OAS 一行**：wrapper 在 gateway 侧，符合零侵入原则。

### 防护测试

```python
def test_script_py_hardcodes_oas1():
    """上游一旦改了 script.py 的启动逻辑，这里会失败提醒重新评估 wrapper。"""
    tail = src[src.rindex("if __name__"):]
    assert 'Script("oas1")' in tail

def test_runner_receives_correct_account():
    """搭最小假 OAS 树，断言 runner 把传入的账号名交给了 func。"""
    m.start("xiaoB")
    assert (tmp / "got_account.txt").read_text().split()[0] == "xiaoB"
```

### 测试

```
gateway/tests_runner.py   3 passed
gateway/tests_proc.py    11 passed（新增账号名传递断言）
```

### 教训

之前 `tests_proc.py` 用的是**假 `script.py`**，它当然会正常跑——
测试通过只证明"subprocess 起得来"，**没有覆盖账号名传递这条关键路径**。
换成能在真实路径上记录账号名的假 OAS 树之后，才具备验证能力。


---

## 23. 真实 OAS 容器端到端验证（重要）

用 Docker 里真实的 OAS（Python 3.10 + 全部依赖）跑通全链路，
**发现并修复了 3 个只有真跑才暴露的问题**。

### 环境

```bash
./scripts/oas-docker.sh build       # 基于 vendor/oas/deploy/docker/Dockerfile
docker run --user $(id -u):$(id -g) -e HOME=/tmp ...   # 关键：以宿主 UID 运行
```

### 问题 1：设备类错误被归到 UNKNOWN_SCREEN

真实日志：

```
CRITICAL No available device found, auto device detection cannot work,
         please set an exact serial in Alas.Emulator.Serial instead of using "auto"
```

这条被兜底规则判成 `UNKNOWN_SCREEN`（"卡在不认识的界面"）——完全错误。
它是**设备没连上**。

修复：`_TEXT_RULES` 增加设备类规则

| 匹配 | 归码 |
|---|---|
| `no available device` / `未检测到设备` | `EMULATOR_UNREACHABLE` |
| `list_package() failed` / `connect failed` / `adb fail` | `EMULATOR_UNREACHABLE` |

### 问题 2：错误码复用了状态名 NEEDS_HUMAN

`NEEDS_HUMAN` 在契约里是**状态值**（`state.changed` 的 `to`），不是错误码。
tap 把它当 error code 用，`main.py` 还靠 `code == "NEEDS_HUMAN"` 触发状态变更——
**语义重载**，改一边会牵连另一边。

修复：新增错误码 `HUMAN_TAKEOVER`，与状态 `NEEDS_HUMAN` 解耦。

### 问题 3：Docker 留下 root 拥有的文件

容器默认以 root 运行，会在 `vendor/oas` 下留下 root 所有的
`log/`、`__pycache__`、`config/*.lock`，导致宿主机后续 `git`/`rm` 报
`Permission denied`。

修复：`scripts/oas-docker.sh` 的 `run`/`shell` 都加 `--user $(id -u):$(id -g)`
与 `-e HOME=/tmp`。实测 root 文件数 4 → 0。

### 端到端结果

```
$ docker run ... oas_runner.py template
  → <<< DETECT DEVICE >>> → No available devices → Request human takeover

gateway 收到 25 条事件（acc=template）：
   6  schedule.changed  {"running": {"name": "Restart", ...}, ...}
  20  error             {"code": "EMULATOR_UNREACHABLE", "hint": "No available device found..."}
  22  error             {"code": "HUMAN_TAKEOVER", "actions": ["view_screenshot","resume","skip"]}
```

三件事同时验证了：
1. **runner 传对了账号名**（事件挂在 `template` 下，不是 `oas1`）
2. **schedule.changed 是真实调度数据**（Restart 任务、next_run 时间）
3. **错误映射修正生效**

### 教训

前 22 节的所有验证都建立在「假 OAS + 真实日志回放」上。
**真跑一次就发现 3 个问题**——其中「错误码归错类」会让 AI 拿着错误的
`EMULATOR_UNREACHABLE` 之外的码去选动作，直接影响处置质量。


---

## 24. submodule 忽略策略

### 问题

`vendor/oas` 是 submodule。OAS 运行时必然改写 `config/template.json`
（`config_name` 从 `"oas"` 改成账号名，并补全 270+ 行默认值）。

结果每次跑完：

```
$ git status
 m vendor/oas        ← 看不出是真改了代码还是只是运行时产物
```

### 为什么不能改上游 .gitignore

OAS 的 `.gitignore` 里有：

```
config/*.json
!config/template*.json      ← template.json 是例外，必须被跟踪
```

`template.json` 正是**唯一被跟踪且会被运行时改写**的文件。改上游规则会
影响所有使用者，且违背「不改 OAS」的原则。

### 做法：`skip-worktree`

只动本仓库 submodule 的**索引标志**：

```bash
git -C vendor/oas update-index --skip-worktree config/template.json
```

标记后 `git status` 为 `S`，本地改动不再显示。

### 必须知道的副作用

1. **`skip-worktree` 的文件无法被 `git checkout` 恢复**——
   实测 `git checkout -- file` 会静默失败，文件保持被改状态。
   必须先 `--no-skip-worktree` 再 checkout。
2. **它是本地索引状态**，新克隆的仓库不会自带。
   所以 `scripts/bootstrap.sh` 里加了一步自动 apply。
3. `git submodule update` 可能重置它，重跑脚本即可。

### 脚本

`scripts/oas-submodule-ignore.sh`

| 子命令 | 作用 |
|---|---|
| `apply` | 标记（默认） |
| `status` | 查看哪些被标记、当前改动 |
| `restore` | 先 `--no-skip-worktree` 再 checkout，还原干净内容 |

### 实测

| 项 | 结果 |
|---|---|
| apply 后标志 | `S config/template.json` |
| 真实 OAS 跑完后的 submodule status | **空**（`template.json` 确实被改成 `config_name: template`） |
| 主仓库 `git status` | 不再出现 `m vendor/oas` |
| restore 还原内容 | ✅ 恢复为 `config_name: "oas"` |
| restore 后标志清除 | ✅ |

```
scripts/tests-submodule-ignore.sh   5 断言全过
```

### 没有加进忽略列表的东西

只列了 `config/template.json` 一个文件。刻意**不**把 `config/`、`log/`、
`__pycache__/` 加进来——后三者已被 OAS 自己的 `.gitignore` 覆盖，
而滥用 `skip-worktree` 会让人看不出真正的代码改动。

原则：**只忽略「运行时必然被改写」且「被 git 跟踪」的文件**，
两个条件必须同时成立。


---

## 25. M3：截图查看 / 通知持久化 / 向导

上一节盘点出「按钮存在但功能不存在」的问题，这里全部补齐。

### 25.1 截图查看（`GET /screenshot`）

**问题**：处方卡片和通知里都有「看截图」，点了只返回
`这是查看证据的动作，不需要执行；请打开日志与截图` —— 但**没有任何地方能看到截图**。
AI 都能看截图了，用户反而不能。

三个根因，全修了：

| 根因 | 修法 |
|---|---|
| `screen_dir` 没进运行时投影 | `rt["last_error"]` 保留 `screen_dir` |
| 截图端点不存在 | 新增 `GET /screenshot?index=` 与 `GET /screenshots` |
| 前端把 view_screenshot 当"执行动作"发 POST /actions | 改为直接打开查看器 |

**端点**：

```
GET /api/accounts/{id}/screenshots[?span=]   → {count, items:[{index,name}], resolved}
GET /api/accounts/{id}/screenshot?index=-1    → PNG（Cache-Control: no-store）
```

`index=-1` 表示最后一张（出错那一刻）。四种错误码有明确 detail：
`NO_SCREENSHOT` / `SCREENSHOT_NOT_FOUND`（路径映射失败）/ `SCREENSHOT_EMPTY` / `INDEX_OUT_OF_RANGE`。

前端 `ScreenshotViewer.svelte`：全屏、←→ 翻页、Esc 关闭、显示 `4 / 4`。

### 25.2 通知持久化

**问题**：通知只在前端内存，**刷新页面未读数和聚合全丢**，「标记已读」等于白做。

设计上通知**不是独立对象**，而是从 `error` 事件派生的视图：
- 同一（账号, 错误码）24h 内聚合，`count` 累加 —— 与前端原规则一致
- 只有**用户意图**（已读/忽略）落库，聚合视图每次重算

这样事件流仍是唯一真相源，不会出现两份数据打架。

```
GET  /api/notifications[?include_dismissed=]  → {items, unread}
POST /api/notifications/read    {ids}  → ids 省略表示全部
POST /api/notifications/dismiss {ids}
```

实测：标已读 → **重启 gateway 后仍是已读**。

### 25.3 向导

按 UI-SPEC §5 实现，三条硬要求都满足：

| 要求 | 实现 |
|---|---|
| 右上角**始终**有「跳过」 | ✅ 任意步骤可见 |
| 探测失败**不进死路** | ✅ 有「手动填 ADB 地址」，可手输 `host:port` |
| 第 3 步显示预计耗时 | ✅ 右侧面板实时显示 + 任务清单 |

配套 `GET /schema/routines`（3 个方案）与 `POST /accounts`（写 OAS 配置文件）。

`estimate_source` 区分 `history`（来自历史统计）/ `estimate`（兜底估算），
不让用户误以为是实测值。

### 25.4 顺带修的三个回归

1. **账号列表为空**（移除 mock 后引入）
   `hydrate()` 用 `patchAcc()` 打补丁，但它只改已有项、不新增——
   mock 移除后列表为空，补丁全部落空，界面显示 0 个账号。
   改成用服务端列表**重建**，新增 `mergeAccount()`。

2. **`issue` 字段从未透传**
   gateway 存了 `last_error` 但没返回，前端 `acc.issue` 永远 undefined，
   处方卡片连带「看截图」按钮都不渲染。现在返回 `{code,title,desc,actions,has_screenshot}`。

3. **账号不会自动发现**
   `ACCOUNTS` 原本是硬编码 3 个。现在启动时扫 `OAS_ROOT/config/*.json`，
   所以向导创建的账号重启后仍然在。

### 测试

```
gateway/tests_m3.py   6 passed
  - 通知聚合 / 跨账号不合并 / 已读持久化 / 忽略 / has_screenshot
  - routines 结构
全部回归：m3 6 / m1 6 / runner 3 / proc 11 / actions 6 / ai 21 /
          vision 11 / screens 13 / hotload 8 / schema 13 / web 6 组 / parser 15
```

浏览器实测：截图查看器（4/4、320×180 加载成功）、向导全流程（4 步 → 创建成功）。
