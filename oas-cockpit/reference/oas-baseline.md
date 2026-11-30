# OAS 引擎现状事实清单（设计依据）

> 基线仓库：`refreshcoder/OnmyojiAutoScript` @ `local-patches` 分支 `0c7bd68`（自维护 fork，钉在 vendor/oas submodule）
> 所有行号对应该提交，改动后请以 `grep -n` 复核。
> 用途：换设备后**不必带 OAS 仓库**也能核对设计里引用的每个事实；实现改造时按 §6 的 3 处最小改动落手。

---

## 1. 进程与实例模型

| 事实 | 位置 |
|---|---|
| 一个「配置文件」= 一个「实例」= 一个子进程名，`config/*.json` 的 stem 直接当实例列表 | `module/server/config_manager.py:12 all_script_files()` |
| 子进程由 `multiprocessing.Process(target=func, name=config_name)` 启动，`daemon=True` | `module/server/script_process.py:33 start()` |
| 进程状态只有 4 个值：`INACTIVE / RUNNING / WARNING / UPDATING` | `module/server/script_process.py:16 class ScriptState(int, Enum)` |
| 子进程 → 主进程：日志走 `multiprocessing.Pipe(False)`，状态走 `multiprocessing.Queue` | `module/server/script_process.py:30, :44, :103-106` |
| 多实例互斥：`log/.queue_state.json` + `FileLock`，持有者写心跳，`STALE_TIMEOUT=300s` 视为崩溃可抢占 | `module/config/instance_guard.py:33-41` |
| 排队模式开关与空闲阈值是**用户可见参数**（`queue_mode`、`queue_idle_threshold`） | `tasks/Script/config_optimization.py:36-38` |

**结论**：`InstanceGuard` 的 token/心跳/队列语义不应出现在界面上，界面只暴露 `QUEUED` + 「前方 N 个 · 预计 X 分钟」。

## 2. 调度器

| 事实 | 位置 |
|---|---|
| 三种规则：`FILTER`（默认，按开发者配置的顺序）/ `FIFO` / `PRIORITY` | `tasks/Script/config_optimization.py:14 class ScheduleRule`；`module/config/scheduler.py:22 schedule()` |
| `FIFO` 按 `next_run` 排序，并强制把 `Restart` 插到第一位 | `module/config/scheduler.py:52 fifo()` |
| `PRIORITY` 先按 `priority` 分组，组内再 FIFO | `module/config/scheduler.py:68 priority()` |
| 三个列表直接暴露给前端：`{running, pending, waiting}`，元素为 `{name, next_run}` | `module/config/config.py:244 get_schedule_data()` |
| `running` **只有当 `task.next_run < scheduler_update_dt` 时才非空**（界面上看不出来的隐含语义） | `module/config/config.py:252` |
| 没有任何任务等待/挂起时会 `raise RequestHumanTakeover` | `module/config/config.py:236-241` |
| 任务的下次运行时间由 `task_delay(task, success=, target=)` 写入，支持自定义 target | `module/config/config.py:task_delay` |

**结论**：`next_run` 只是数据源；界面必须把它投影成 24h 时间轴 + 相对时间（「还有 4 分钟」）。`schedule_rule` 对新手隐藏，放进「高级/调度」组。

## 3. HTTP / WS 接口全景（改造前的基线）

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/home/test`、`/home/home_menu` | 后者返回空结构 `{'Home': [], 'Updater': [], 'Tool': []}` |
| POST | `/home/notify_test` | 测试通知 |
| GET | `/home/kill_server` | 置位 `signal_kill_server`，主循环停所有子进程后退出 |
| GET | `/home/update_info`、`/home/execute_update` | updater（pull + 结束所有脚本） |
| PUT | `/home/chinese_translate`、GET `/home/additional_translate` | i18n |
| GET | `/home/export_diagnostic` | 打诊断 zip |
| GET | `/script/script_menu` | `mm.config_cache('template').gui_menu_list`（菜单 = args.json 投影） |
| GET | `/script/config_list`、`/script/config_all`、`/script/config_new_name` | 配置（=实例）列表 / 生成新名 |
| POST | `/script/config_copy`、PUT `/script/config`（rename）、DELETE `/script/config` | 增删改 |
| PUT | `/script/config/task/copy`、`/script/config/task/group/copy` | 跨实例复制任务/参数组 |
| GET | `/script/{name}/start`、`/script/{name}/stop` | **上游漏 `await`，已打补丁**：`script_router.py:109,118` 注释 `YYS-await-patch` |
| GET | `/script/{name}/{task}/args` | 返回某任务的参数树 |
| PUT | `/script/{name}/{task}/{group}/{argument}/value?types=...` | 单参数写入，**类型靠 query 字符串**，`time_delta` 用手写解析 |
| PUT | `/script/{name}/{task}/sync_next_run?target_dt=...` | 改 `next_run` 并广播 schedule |
| GET | `/script/{name}/state`、`/script/{name}/log` | **SSE 桩**：`yield "data: Hello, SSE!"` / `"data: log"`（`:179`） |
| WS | `/script/ws/{name}` | 文本协议：`get_state / get_schedule / start / stop`，只推 `{state}`、`{schedule}`、`{log}` |
| —— | `/tool/annotator/**` | 图像标注工具（36 个端点），与运行界面无关，保持原样 |

`ScriptWSManager`：`active_connections` 列表 + 逐条 `send_json`，无 seq、无快照/增量、重连即丢。

**结论**：
1. 新前端必须自带 `snapshot + seq 增量 + last_seq 续传`，不能复用这套 WS 语义。
2. 「点启动没反应」类问题的根因是**缺回执**：命令走 GET + 无返回体，UI 只能轮询推断。
3. 旧路由全部保留（OASX 仍可用），新 UI 只加 `/api/*`，可逐账号迁移。

## 4. 配置 schema（GUI 表单的现状来源）

`module/config/argument/` 下：

| 文件 | 作用 |
|---|---|
| `argument.yaml` | 参数定义（值/默认/option） |
| `task.yaml` | 任务 → 参数组（如 `Restart: [Scheduler]`） |
| `menu.json` | 侧边栏菜单结构 |
| `gui.yaml` | GUI 文案（i18n 键） |
| `args.json` | **构建产物**：57 个组的展开树，供前端直接渲染 |

`args.json` 每个参数节点的可用键只有：
`type, value, valuetype, option, display(show|hide), validate, mode, cn, en, jp, tw`
→ **没有** `depends_on / help / restart / 单位 / 预设 / 影响面`。这就是界面只能全量平铺的原因。

快照：`snapshots/args.sample.json`（Alas/General 两组完整）、`snapshots/args.groups.txt`（57 个组名）、`task.yaml`、`menu.json`、`gui.yaml`。

**结论**：加 `x-ui` 命名空间（向后兼容，旧 UI 忽略），由 gateway 投影成 `FormSchema`，前端做通用渲染器。

## 5. 日志与错误

| 事实 | 位置 |
|---|---|
| 三套 Formatter：file / console(rich) / flutter | `module/logger.py`（`flutter_formatter` 供 GUI 用） |
| 日志文件按天：`log/<date>_<pyw_name>.txt`，14 天清理 | `module/logger.py:set_file_logger()` / `cleanup_logs()` |
| 错误现场：`log/error/<ts_ms>/` 存最近 60 张截图 + log.txt（受 `script.error.save_error` 控制） | `script.py:save_error_log()` |
| 唯一的「需要人」信号是异常 `RequestHumanTakeover` | `module/exception.py:56` |
| 敏感信息会被打码（`handle_sensitive_image`） | `script.py:save_error_log()` 内调用 |

**结论**：错误分类器放在 tap 层（按异常类型 + 最后一张截图 + 关键词），映射成 `code/hint/actions[]`；截图不进事件流，按需从 `log/` 取。

## 6. 引擎侧最小改造（3 处，均向后兼容）

> 目标：**不动 `tasks/**`、不动调度逻辑**；tap 挂了界面降级为轮询，引擎照常跑。

### (1) `module/logger.py` — 增加 NDJSON handler

```python
class NDJsonHandler(logging.Handler):
    """与现有 Formatter 并存，只多写一份结构化文件。异常一律吞掉。"""
    def emit(self, record):
        try:
            self.stream.write(json.dumps({
                "v": 1,
                "ts": datetime.fromtimestamp(record.created).astimezone().isoformat(),
                "lvl": record.levelname.lower(),
                "msg": record.getMessage(),
                "logger": record.name,
                "file": record.filename, "line": record.lineno,
                "acc": os.environ.get("OAS_ACCOUNT", ""),
                "run": os.environ.get("OAS_RUN", ""),
            }, ensure_ascii=False) + "\n")
            self.stream.flush()
        except Exception:
            pass
```

落盘路径：`log/events/<account>/<yyyy-mm-dd>.ndjson`（跨平台、崩溃可恢复、可重放）。

### (2) `script.py` — 状态/任务迁移处补发事件

`state_queue.put(...)` 的位置**并列**调用 `emitter.emit(...)`（封装成小函数，内部 try/except）。重点事件点：

- `Script.run()` 开头/结尾 → `run.started` / `run.finished`
- `task_call` / `get_next` 前后 → `task.started` / `task.finished`（含 `result: ok|fail|skip|abort` 与耗时）
- 捕获 `RequestHumanTakeover` → `error{code,hint,actions}` + `state.changed`
- 每轮截图/步骤 → `task.step{step, progress}`（注意降频，默认 ≤1 条/2s）

### (3) `module/config/config.py` — 发出 `schedule.changed`

在 `task_delay()`、`task_call()`、`get_next()` 更新完 `pending_task / waiting_task` 之后发一条 `schedule.changed`（payload 复用 `get_schedule_data()` 的结构），替代前端轮询。

> 事件契约见 `event-contract.md`。

## 7. 现有 OASX 对接面（迁移期必须保持可用）

- 前端要的 3 个数据源：`/script/script_menu`（菜单）、`/script/config_all`（实例）、`WS /script/ws/{name}`（状态/日志/schedule）。
- 因此**旧 WS 协议不要动**；新 gateway 另开 `/api/*` 与 `/api/stream`。
- 「谁持有执行权」靠 `log/.queue_state.json`：迁移时提供「由 Cockpit 接管 / 交还 OASX」开关，本质是切换子进程的启动方。

## 8. 运行时依赖（新 gateway 可复用，不必新增重依赖）

`fastapi==0.104.1`、`starlette==0.27.0`、`uvicorn==0.38.0`、`pydantic==2.10.0`、`websockets`（starlette 自带）、`filelock`（已在 `instance_guard` 中使用）。
新增建议：`watchfiles`（tail NDJSON）、`sqlite3`（标准库，历史/统计）。