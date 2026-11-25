# OAS Cockpit —— OASX 的替代方案设计

> 目标：把 OAS 的"强大"变成"不用学就会用"。
> 约束：**引擎（script.py / tasks/）一行逻辑不改**，先做一层控制面 + 全新前端，可与 OASX 并存、随时回滚。

---

## 0. 结论先行（TL;DR）

| 维度 | OASX 现状 | 替代方案 |
|---|---|---|
| 可见概念 | 5 个：配置文件 / 实例 / 任务 / 参数组 / 调度（next_run、优先级、过滤规则） | **3 个**：账号 Account、方案 Routine、运行 Run |
| 首次上手 | 建配置 → 进任务页 → 逐个勾选 → 调参数组 → 设 next_run → 启动 | **三步向导，然后只有一个按钮"开始"** |
| 主状态 | 开关 + 表格里一堆 `next_run` 时间戳，要自己脑内排序 | **一张卡：现在在干什么、下一步、为什么停下** |
| 配置 | 57 个参数组平铺、靠记忆找 | **默认只露 ~12 项常用，其余折叠；顶部搜索；改动可撤销** |
| 出错 | 弹窗 / `RequestHumanTakeover` / 日志里翻 | **处方卡片：原因 + 3 个可点动作（重试 / 跳过 / 重连模拟器）** |
| 日志 | 管道直推、切账号即丢、无历史 | **结构化事件流，可过滤/搜索/回溯，落盘可重放** |
| 状态一致性 | UI 自己推断（上游漏 `await` → "点启动没反应"） | **服务端权威状态机 + 快照/增量事件，UI 只渲染不猜** |
| 扩展 | 加任务要改前端 | **schema 驱动表单，加任务 0 前端改动** |

一句话架构：**Engine（不动） → Tap（事件埋点，只写文件） → Gateway（控制面 HTTP/WS） → Cockpit（Web UI，可 Tauri 套壳）**。

---

## 1. 现状解剖：负担到底从哪来

不是"界面丑"，是**概念泄漏**（用户被迫理解内部实现）。逐条对应到代码：

1. **配置文件 = 实例 = 账号**。
   `module/server/config_manager.py: all_script_files()` 用 `config/*.json` 当实例列表，`ScriptProcess(config_name)` 直接拿它当进程名。于是"我想多开一个号"在 UI 上表达成"新建/复制一个 json"。用户学到的第一个概念就是实现细节。

2. **调度器把内部数据结构直接铺在界面上**。
   `module/config/config.py: get_schedule_data()` 返回 `{running, pending, waiting}` 三个列表，每个元素 `{name, next_run}`。OASX 原样渲染成三张表 + 时间戳字符串。用户要自己在脑内做排序、算"还有几分钟"、判断"这到底是排上了还是没排上"（`running` 只有在 `next_run < scheduler_update_dt` 时才非空，这个语义界面上完全看不出来）。
   同时 `TaskScheduler` 有 Filter / FIFO / Priority 三种规则（`module/config/scheduler.py`），是第四个需要理解的概念。

3. **状态由 UI 推断，不是服务端权威**。
   证据就在你自己的分支里：`module/server/script_router.py` 的 `script_start/stop` 上写着 `YYS-await-patch: 上游漏了 await，协程从未执行 -> 点"启动"没反应`。这类 bug 的根因是 **UI 发送意图后没有权威回执**，只能靠"等一下再看状态"来猜。SSE 端点（`/{script_name}/state`、`/log`）干脆是桩：`yield "data: Hello, SSE!"`。

4. **参数 schema 信息量不足**。
   `module/config/argument/args.json` 每个参数只有 `type / value / valuetype / option / display(show|hide) / validate / mode / i18n`。没有"这个参数依赖那个开关"、"改这个要重启才生效"、"这个值会让任务跑更久"这类信息。于是 57 个组的表单只能全量平铺，用户靠标签文字猜。

5. **日志是管道不是流**。
   `script_process.py` 用 `multiprocessing.Pipe(False)` 把子进程日志送给主进程，再 WS 推给 UI。切账号/重连即丢，没有历史，没有结构（级别/任务/span 都要正则去抠），没法回答"昨晚 3 点为什么停了"。

6. **单一错误出口**。
   `RequestHumanTakeover` 一路冒泡，UI 能做的只有"提示 + 停"。而真实故障是分型的：模拟器没起来 / 游戏闪退 / 体力用完 / 活动结束了 / 卡在某界面 / 网络抖。用户拿不到类型，就只能进群问。

**小结：OASX 是一场"实现的可视化"，不是"意图的可视化"。**

---

## 2. 设计原则（后面每个决策都能追溯到这几条）

1. **服务端权威**：任何状态都必须来自服务端事件，UI 不允许"乐观地以为成功了"。按钮点击 → 立即回执 `accepted/rejected` → 再由 `state.changed` 驱动界面。
2. **一个屏幕一个主操作**：主屏唯一主按钮是"开始/暂停"。其余全是次要操作。
3. **渐进披露**：常用 12 项参数默认可见，其余折叠进"高级"；高级里也按组折叠 + 可搜索。
4. **用时间轴代替时间戳**：不显示 `2026-11-13 21:03:00`，显示"21:03（还有 4 分钟）"和一条 24 小时甘特。
5. **错误必须可执行**：每个错误必须携带 `reason`（人话）+ `actions[]`（可点）+ `log_span`（证据链接）。没有可执行动作的错误不允许出现在界面上。
6. **可撤销重于可确认**：不做"你确定吗"串弹窗，做"已保存 · 撤销"。
7. **默认值即最优解**：新手永远不需要进"高级"，脚本就已经能跑得很好。

---

## 3. 概念模型

把用户的词汇表从 5 个压到 3 个（括号内为用户不可见）：

```
Account 账号        一个游戏账号 + 一个模拟器。用户只填"名字"和"选模拟器"。
  └ Routine 方案     一串"要做什么"的清单 + 一张时间表。可复用、可分享、内置预设。
      └ Run 运行     点"开始"产生的一次执行。有开始/结束、轨迹、结果、截图。
          └ (Task 任务)  引擎内部概念，UI 里只在"正在做什么"和"时间轴"出现，不作为管理单元。
```

映射到现有数据（零迁移成本）：

| 新概念 | 现有实现 |
|---|---|
| Account | `config/<name>.json`（一个文件就是一个账号，保留原文件名/原名以便与 OASX 共存） |
| Routine | `Account` 里的 `script.optimization` + 各任务的 `scheduler.enable/next_run/priority` + 新增 `routine_id` 字段 |
| Run | 新增 `log/runs/<account>/<run_id>.json`（由 Tap 生成，纯派生数据，删了不影响引擎） |

**关键取舍：Task 不上前台。** 用户不需要"管理任务列表"，他需要"我的号今天该做什么"。任务清单以 Routine（预设方案）形式呈现：`日常一键`、`周一寮活动`、`御魂刷满`、`只签到`。想看细节再展开成任务清单（勾选）。

> 兼容：高级设置里仍然可以把 Routine 展开成原始的任务勾选表 —— 老用户不失去任何能力，新用户不必看见。

---

## 4. 信息架构与界面

### 4.1 主屏（Cockpit）

```
┌──────────────────────────────────────────────────────────────────────────────┐
│ ● 2 运行中   1 待处理    ● 引擎 v1.2.3 已更新         ⌘K 命令     🔔 3      │
├────────────┬─────────────────────────────────────────────────────────────────┤
│ 账号        │  大天狗（MuMu 12 · 1280×720）              [暂停]  ⋯            │
│            │  ┌────────────────────────────────────────────────────────────┐ │
│ ● 大天狗   │  │ 正在执行   御魂·八岐大蛇                                  │ │
│   战斗中    │  │ 第 37 轮 · 战斗中      已用 01:12:04      ▓▓▓▓▓▓▓░░░ 62%  │ │
│            │  │ 队列：悬赏封印(12m) → 小猫咪(18m) → 寮突破(20:00)          │ │
│ ◐ 小号A    │  └────────────────────────────────────────────────────────────┘ │
│   排队中    │  ┌── 今日时间轴 ────────────────────────────────────────────┐  │
│            │  │ 08 ─ 09 ─ 10 ─ 11 ─ 12 ─ 13 ─ 14 ─ 15 ─ 16 ─ 17 ─ 18 ─ 19 │  │
│ ▲ 小号B    │  │ ███签到███ ████御魂████████████ ┃now          ▒▒寮突破▒▒  │  │
│   需处理    │  └──────────────────────────────────────────────────────────┘  │
│            │  ┌── 需要你处理 ───────────────────────────────────────────┐   │
│ ＋ 添加账号 │  │ ⚠ 小号B：模拟器未响应（3 次重连失败）                    │   │
│            │  │   [重连模拟器]  [跳过该实例]  [看日志]                   │   │
│            │  └──────────────────────────────────────────────────────────┘   │
│            │   概览   时间轴   日志   配置   历史                          │
└────────────┴─────────────────────────────────────────────────────────────────┘
```

要点：
- 左栏是**账号**，不是"配置文件"。每项只有一个状态点 + 一行"在干嘛"。带 `●`/`◐`/`▲` 三态色 + 文字，不靠颜色单独编码（无障碍）。
- 主区顶部永远回答三个问题：**现在在做什么 / 接下来做什么 / 有没有卡住**。
- 全局错误只有一个入口（右栏"需要你处理"+ 顶部 badge），不再有躲在各处的红字。

### 4.2 账号工作台（点进账号）

五个标签，顺序按使用频率：

1. **概览**：当前任务/步骤/进度/耗时、队列、下一次调度、今日统计（完成 8/成功 7/失败 1）、"今天比昨天慢 12 分钟"这类趋势。
2. **时间轴**：24h 甘特，左键拖拽即可改某个任务的计划时间（等价于改 `next_run`，但要二次确认的只有"会打断当前运行"的情况）。
3. **日志**：结构化流（见 §6），默认 `INFO` + 折叠重复行（`×37`），顶部有 `任务` / `级别` / `只看出错` / `跟随` 过滤器，`⌘F` 搜索，点某行展开上下文 ±10 行 + 当时的截图缩略图。
4. **配置**：schema 驱动表单（见 §7.1），顶部搜索框（输入"体力"直接跳到相关参数）、保存条（`已应用 · 撤销`）、"改这个需要重启任务"徽章。
5. **历史**：按天/按任务的成功率、平均耗时、失败原因分布；"复制昨天的方案"。

### 4.3 空状态与首次运行

三步向导（全屏，可以被跳过）：

1. **选模拟器**：自动探测（`adb devices` + 常见模拟器端口），列表点选；失败则给"手动填 ADB 地址"。
2. **给号起个名**：预填 `大天狗`、`小号1`（从上次登录记忆/随机不重复）。
3. **选方案**：`日常一键`（默认选中）/ `只签到` / `全部拉满`，右侧显示"这个方案今天大概会跑 3 小时 20 分"（用历史数据估算）。

完成后主屏就一个绿色按钮 **[开始]**。这是全部。

---

## 5. 状态机（服务端权威）

```
                 ┌──────────────┐
   (新建/空闲) → │    IDLE      │ ←──────────────┐
                 └──────┬───────┘                │
                        │ 用户点开始 / 到达调度时间
                        ▼                        │
                 ┌──────────────┐  拿到模拟器令牌  │
                 │   QUEUED     │ ───────────────┤ (instance_guard 排队，界面显示"前方还有 1 个")
                 └──────┬───────┘                │
                        ▼                        │
                 ┌──────────────┐  启动失败       │
                 │  PREPARING   │ ──→ NEEDS_HUMAN│
                 │ (起模拟器/登录)│                │
                 └──────┬───────┘                │
                        ▼                        │
                 ┌──────────────┐  任务间隙       │
                 │   RUNNING    │ ──→ WAITING ───┘ (下一次调度)
                 │ task + step  │
                 └──────┬───────┘
              ┌─────────┼──────────┐
              ▼         ▼          ▼
        COOLDOWN    NEEDS_HUMAN  CRASHED
       (防封冷却)   (原因+动作)   (有崩溃转储)
```

每条迁移都携带 `from / to / reason / at / by(user|scheduler|engine)`，**打印在概览页状态徽标上**（hover 显示 reason）。用户永远知道"为什么它没在跑"。

`NEEDS_HUMAN` 的原因枚举（尽量穷举，落到人话 + 动作）：

| code | 人话 | 动作 |
|---|---|---|
| `EMULATOR_UNREACHABLE` | 模拟器未响应（3 次重连失败） | 重连 / 打开模拟器 / 换设备 |
| `GAME_CRASHED` | 游戏闪退 | 重启游戏 / 重启模拟器 |
| `UNKNOWN_SCREEN` | 卡在不认识的界面（附截图） | 看截图 / 手动处理 / 重新识图 |
| `RESOURCE_EMPTY` | 体力/门票用完了 | 停止今天的任务 / 改用其他方案 |
| `ACTIVITY_ENDED` | 活动已结束，任务无意义 | 关闭该任务 / 改方案 |
| `NETWORK` | 网络异常 | 重试 / 稍后再跑 |
| `CONFIG_INVALID` | 配置不合法（指向具体参数） | 跳到该参数 / 用推荐值 |
| `MANUAL_STOP` | 你手动停的 | 继续 |

> 实现上，`module/exception.py` 里每一类异常在 Tap 层映射到上表，**不侵入任务代码**（按异常类型 + 关键词 + 最后一张截图做分类，分类器独立可迭代）。

---

## 6. 事件契约（这是整个方案的地基）

一切 UI 都由一条多路复用的事件流驱动。子进程（Tap）写 NDJSON 到 `log/events/<account>/<yyyy-mm-dd>.ndjson`，Gateway tail 这些文件（跨平台、崩溃可恢复、可重放去年今日的现场）。

```jsonc
{ "v":1, "seq":10231, "ts":"2026-11-13T21:03:11.412+08:00", "acc":"datengu", "run":"r-8f21",
  "type":"task.step",
  "span":"sp-12", "parent":"sp-3",          // 树形：run → task → step
  "data":{ "task":"Orochi", "step":"战斗结算", "progress":0.62 } }
```

事件类型（首版只要这些）：

| type | data | UI 用途 |
|---|---|---|
| `run.started` / `run.finished` | `reason`, `duration`, `result` | 历史、Run 卡片 |
| `state.changed` | `from`, `to`, `reason`, `by` | 状态机、徽标、toast |
| `task.started` / `task.finished` | `task`, `result: ok/fail/skip/abort`, `why` | 时间轴块、统计 |
| `task.step` | `step`, `progress`, `eta` | "正在做什么"大字 |
| `schedule.changed` | `pending[]`, `waiting[]`, `running{}` | 时间轴、队列（替代 `get_schedule_data` 轮询） |
| `log` | `level`, `text`, `span` | 日志面板 |
| `screen` | `png_b64` 或 `screen_id` | 错误处方里的截图、调试 |
| `error` | `code`, `hint`, `actions[]`, `span` | 处方卡片 |
| `config.changed` | `paths[]`, `by`, `requires_restart` | 配置页乐观更新对账 |

**连接协议**：WS 建连后先发 `snapshot`（全部账号的当前状态 + 每个账号最近 200 条事件 + 当日 schedule），随后发 `{seq, event}` 增量；客户端带着 `last_seq` 重连即可续传，落库缺口则由 Gateway 从 NDJSON 补齐。**这样"点启动没反应"在结构上不可能发生**：要么拿到 `accepted` 回执 + 后续 `state.changed`，要么拿到 `rejected{reason}`。

REST（薄，基本只做命令 + schema）：

```
GET  /api/accounts                     → 账号列表 + 状态
POST /api/accounts                     → 向导式创建
POST /api/accounts/{id}/runs           → 启动（幂等，返回 run_id）
DEL  /api/accounts/{id}/runs/current   → 停止
POST /api/accounts/{id}/actions/{act}  → 处方动作：reconnect / skip / retry / open_screenshot
GET  /api/schema/tasks                 → 任务 + 参数组 + 参数（由 args.json/task.yaml 投影）
GET  /api/schema/routines              → 内置方案列表
PUT  /api/accounts/{id}/config         → 批量改参数（返回 diff + requires_restart）
GET  /api/accounts/{id}/runs?from=&to= → 历史
GET  /api/accounts/{id}/events?since=  → 事件回溯（断线/翻历史用）
WS   /api/stream                       → 全局多路事件流
```

旧端点保留：`/script_router` 那套原样存在（OASX 仍可用），新 UI 只调 `/api/*`。**两套并存 = 可以逐账号迁移。**

---

## 7. 可扩展性

### 7.1 Schema 驱动表单（加任务 0 前端改动）

现有 `args.json` 已经是机器可读的，只缺"提示类"信息。做法：**在现有 yaml 里加 `x-ui` 命名空间（向后兼容，老 UI 忽略即可）**，Gateway 投影成 `FormSchema`，前端是通用渲染器。

```yaml
Optimization:
  ScheduleRule:
    value: Filter
    option: [Filter, FIFO, Priority]
    x-ui:
      label: 调度规则
      help: 多任务同时到点时，谁先跑
      presets: { 新手: Filter }        # 顶部"推荐值"一键
      impact: schedule                  # 改了→重建时间轴
  QueueMode:
    value: false
    x-ui:
      label: 排队模式
      help: 多个实例排队依次执行，避免同时压服务器
      depends_on: { Optimization.QueueIdleThreshold: true }   # 联动显示
      restart: false
```

渲染器支持的 widget：`switch / select / number(带单位) / slider / time / duration / text / multi-select / team-picker(自定义)`。自定义类型走注册表（和现在 `qml_register_type(PaintImage)` 一个思路，但注册的是 Web Component）。

**校验与预览**：参数改动立刻在 Gateway 侧做一次 `model_validate`（pydantic 已有），非法就地下红字并给出推荐值，不等到运行时才炸。

### 7.2 Routine 声明式（方案可分享）

```yaml
# routines/daily.yaml
id: daily
name: 日常一键
desc: 签到、悬赏、小猫咪、金币妖怪、花合战、地鬼
estimate: 3h20m          # 用历史 run 数据自动刷新
tasks: [Sign, WantedQuests, KittyShop, GoldYoukai, TalismanPass, DemonEncounter]
schedule: { start: "08:00", retry_on_fail: 2, stop_when: energy_empty }
```

用户可"我的方案 → 复制内置方案 → 改 → 导出成 yaml 发群里"。这是社区最喜欢的部分（比让人截图配置 json 强得多）。

### 7.3 插件点

| 位置 | 形式 | 例子 |
|---|---|---|
| Gateway 事件源 | `async def subscribe() -> AsyncIterator[Event]` | 加"模拟器 CPU 占用"事件 |
| 错误分类器 | `code = classify(exception, last_screen)` | 加"卡在秘闻竞速"识别 |
| 处方动作 | `@action("reconnect")` | 加"重启 adb server" |
| 通知渠道 | `Notifier.push(event)` | 复用现有 `module/notify`，但改成"只推你需要处理的" |
| 前端面板 | 注册 tab/卡片 | 加"抽卡记录""御魂掉落统计" |

---

## 8. 技术选型与目录

**Gateway**：Python + FastAPI（复用现有依赖：fastapi 0.104 / uvicorn / pydantic 2.10，零新增大件）+ `watchfiles` tail NDJSON + SQLite（历史/统计，单文件，随包发）。
**Tap**：`module/telemetry/emitter.py`，纯标准库，写 NDJSON + 现有 `state_queue` 双发（保证兼容）。
**前端**：Svelte 5 + TypeScript + Tailwind + `floating-ui`（无 UI 框架包袱，打包 < 150KB gzip），构建产物 mount 到 FastAPI `/` 静态目录 —— **不开 Electron**，浏览器/手机/Pad 都能看；桌面体验用 Tauri 套壳（可选，只为了托盘 + 开机自启 + 全局快捷键）。
> 为什么不上 Flutter：这套界面 90% 是文字密集型（时间轴、日志、表单、diff），Web 技术栈在排版/可搜索性/插件化上优势明显，且能热更新。OASX 的痛点正好是"Flutter 里手写一切 + 跨进程状态同步"。

```
oas-cockpit/
├─ gateway/                 # 控制面（新）
│  ├─ main.py               # FastAPI 入口（:8765）
│  ├─ engine/               # 对 OAS 的唯一耦合层
│  │  ├─ proc.py            # 复用/替换 ScriptProcess（去掉 UI 推断，只上报）
│  │  ├─ tap.py             # tail NDJSON → 事件
│  │  └─ schema.py          # args.json + x-ui → FormSchema
│  ├─ domain/               # account / routine / run / stat
│  ├─ api/                  # REST + WS
│  └─ plugin/               # classifier / actions / notifiers
├─ web/                     # Svelte 5
│  ├─ lib/components/       # AccountCard, Timeline, LogStream, FormRenderer, Prescription
│  └─ routes/               # /  /a/[id]/{overview,timeline,logs,config,history}
├─ routines/                # 内置方案 yaml
└─ prototype/cockpit.html   # 本目录的交互原型（无构建，双击即看）
```

**引擎侧唯一改动（3 处，均向后兼容）**：

| 文件 | 改动 | 风险 |
|---|---|---|
| `module/logger.py` | 加一个 NDJSON handler（同一 Formatter，只多写一份结构化文件） | 极低 |
| `script.py` | 在 `state_queue.put` 旁并列调用 `emitter.emit()`（抽成小函数，异常吞掉） | 低，try/except 包裹 |
| `module/config/config.py` | `task_call/task_delay/get_next` 处补发 `schedule.changed` 事件 | 低，纯新增 |

不动 `tasks/**`，不动调度逻辑。**Tap 挂了 → 界面降级到轮询模式，引擎照常跑。**

---

## 9. 迁移与共存

1. **第一天就能用**：新 UI 直接读写 `config/*.json`，与 OASX 完全同源。用户可以先只用新 UI 看（只读模式），OASX 照旧操作。
2. **逐账号切换**：账号卡片上有"由 Cockpit 接管 / 交还 OASX"开关（本质是谁持有 `log/.queue_state.json` 的执行权 + 谁启动子进程）。
3. **回滚零成本**：新东西全是新增文件（`gateway/`、`web/`、`log/events/`、`routines/`），删掉即回到原状。SQLite 从 NDJSON 重建。
4. **统一 updater**：`module/server/updater.py` 已有 pull/重启能力，Gateway 接管"更新后自动迁移 schema + 重放未完成 run 的收尾"。

---

## 10. 分期计划与验收指标

| 里程碑 | 内容 | 工期（1 人） | 验收 |
|---|---|---|---|
| **M0 骨架** | Gateway + Tap + 只读看板（状态、时间轴、日志） | 1.5 周 | 能看着它跑完一整套日常，不点任何东西 |
| **M1 控制** | 启动/停止/处方动作、WS 快照+增量、错误分类器 | 1 周 | 首日 bug 类问题（点了没反应）为 0 |
| **M2 配置** | schema 表单 + 搜索 + x-ui 提示 + 撤销 | 1.5 周 | 新手不改 yaml 能改任意参数 |
| **M3 方案/向导** | Routine 预设、三步向导、历史统计、按需通知 | 1.5 周 | 新用户从 0 到开跑 ≤ 3 次点击 |
| **M4 打磨** | 时间轴拖拽、Tauri 托盘、多机远程、i18n | 1 周 | 手机上看进度可用 |

可量化指标（上线后自测 + 群内问 5 个用户）：
- 首次运行所需点击 ≤ **3**；
- "它为什么没在跑"定位时间 ≤ **10s**（现状：翻日志 ≥ 2min）；
- 改任意参数所需点击 ≤ **4**（含保存）；
- 无嵌套模态框，无"你确定吗"链；
- 断线/刷新后状态零漂移（快照对账）。

---

## 11. 明确不做（反模式清单）

- ❌ 不做"任务列表 + next_run 表格"作为主界面（它只是时间轴的数据源）。
- ❌ 不做"配置文件"这个概念的用户可见入口（那是磁盘实现）。导出/导入 json 放高级。
- ❌ 不在启动/停止上加确认弹窗（改成可撤销 + 服务端回执）。
- ❌ 不把日志当主要信息通道（日志是证据，不是状态）。
- ❌ 不做全屏"控制台风"黑绿终端审美（信息密度不等于难读）。
- ❌ 不引入需要用户配置的"服务器地址/端口/密钥"（本地默认 127.0.0.1，远程才需要）。

---

## 12. 原型

`../prototype/cockpit.html` —— 单文件、零构建、假数据，可直接双击打开。它演示的不是"配色"，而是**交互契约**：

- 账号卡片 → 工作台五标签；状态点含义一眼可辨；
- 启动/暂停有服务端回执语义（模拟：点击后立即进 `PREPARING`，再 `RUNNING`，并写入事件与日志）；
- 24h 时间轴（past/now/planned 三段视觉）；
- 日志：级别过滤、任务过滤、搜索、跟随、重复折叠、点行看上下文；
- 配置页：搜索跳转、脏标记、`已应用 · 撤销`、`需重启` 徽章、联动参数（排队模式 → 阈值）；
- 处方卡片：真实可点的 3 个动作；
- `⌘K / Ctrl+K` 命令面板（切换账号、启动全部、跳到参数、复制昨天方案）。

用它来对齐"心智负担低"的具体含义，再决定要不要落地。

---

## 13. 主要风险

| 风险 | 缓解 |
|---|---|
| Tap 事件量太大（截图 0.3s 一张） | 截图不进事件流，只在 `error`/用户点击时按需取（`log/` 目录已有）；事件批量 flush |
| 引擎里 `next_run` 与时间轴双向同步会打架 | 时间轴编辑 → 走现有 `PUT /{acc}/{task}/sync_next_run` 语义，服务端回 `schedule.changed` 对账，不做本地乐观写入 |
| 多实例排队语义（`instance_guard` 5 分钟心跳）界面上不好表达 | 就用 `QUEUED` 状态 + "前方 1 个，预计 6 分钟"文案，不暴露 token/心跳 |
| 社区习惯 OASX 的"我要看原始参数" | 配置页有"原始 JSON 视图"开关，只读 + 复制，不删功能 |
| 维护成本（又一套前端） | 前端只有 5 个路由 + 1 个 schema 渲染器，无 UI 组件库定制；Svelte 编译产物是静态文件，无运行时依赖升级压力 |

---

### 一句话

> 别再把 OAS 的内部数据结构搬到界面上。给用户三件事：**它在干什么（状态机 + 时间轴）、我要改什么（schema 表单）、出事了点哪里（处方）**。剩下的交给事件流。