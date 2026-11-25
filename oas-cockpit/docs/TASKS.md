# 任务拆解与接手清单

> 换设备继续工作时，从这里开始。先读三份（按顺序）：
> 1. `../README.md` —— 项目地图与边界
> 2. `DESIGN.md` —— 为什么这么做（架构、状态机、改造点）
> 3. `../reference/event-contract.md` —— 实现时唯一事实来源（字段/接口）
>
> 视觉与交互细节查 `UI-SPEC.md`；核对 OAS 现状查 `../reference/oas-baseline.md`。

---

## 0. 现状（已完成）

- [x] 现状解剖 + 架构方案（`DESIGN.md`）
- [x] 交互规范 v2（`UI-SPEC.md`）
- [x] 可交互原型 v2（`../prototype/cockpit.html`，含账号墙/时间轴拖拽/日志分组/配置预设/向导/断线态/移动端）
- [x] 视觉基线 11 张（`../shots/`）
- [x] 事件与接口契约、OAS 事实清单与快照（`../reference/`）

**未开始**：真正的代码（gateway / tap / 前端工程）。

---

## 1. M0 —— 只读看板（建议第一步，1.5 周）

目标：**不点任何按钮，看着它跑完一整套日常**，且能回答「现在在干什么 / 下一步 / 卡在哪」。

### 1.1 Tap（引擎侧埋点，3 处改动）

- [ ] `module/telemetry/emitter.py`：`emit(type, data, span=None, parent=None)`，内部 try/except；`OAS_ACCOUNT`/`OAS_RUN` 从环境变量或 config 读
- [ ] `module/logger.py`：加 `NDJsonHandler` → `log/events/<acc>/<date>.ndjson`（与现有 3 个 Formatter 并存）
- [ ] `script.py`：在既有 `state_queue.put(...)` 旁并列 `emit(...)`（`run.started/finished`、`state.changed`、`task.started/finished`、`task.step`、`error`）
- [ ] `module/config/config.py`：`task_delay / task_call / get_next` 之后发 `schedule.changed`
- [ ] 验收：跑 1 小时，`seq` 无跳号、无重复；关掉 gateway 引擎照常；`task.step` ≤ 1 条/2s

### 1.2 Gateway（新增，独立进程，不动 OAS 现有 server）

- [ ] `gateway/main.py`：FastAPI，端口 8765，`/api/accounts`、`/api/stream`、`/api/accounts/{id}/events`
- [ ] `gateway/engine/tap.py`：tail NDJSON（`watchfiles`）+ 断点续读（记住每账号 `seq`/offset）
- [ ] `gateway/engine/proc.py`：启动/停止子进程（复用 `ScriptProcess` 语义，但只上报，不做 UI 推断）
- [ ] `gateway/store.py`：SQLite（`events`、`runs`、`tasks`、`stats_daily`），从 NDJSON 可重建
- [ ] `gateway/schema.py`：`args.json` + `x-ui` → `FormSchema`（M2 才需要，M0 只需占位）
- [ ] 验收：`curl /api/accounts` 返回的 `state` 与日志一致；杀掉 gateway 重启后 `snapshot` 与真实状态一致

### 1.3 前端（首版只做 3 屏）

- [ ] Vite + Svelte 5 + TS + Tailwind 工程；产物 mount 到 gateway 静态目录（**不引入 Electron**）
- [ ] 账号墙（读 `/api/accounts`）+ 工作台「概览 / 时间轴 / 日志」
- [ ] WS 客户端：`snapshot` → `event` 增量 → `last_seq` 续传；断线横幅 + 写操作置灰
- [ ] 组件按 `UI-SPEC.md §8` 的契约实现（`StateChip / AccountCard / ScheduleStrip / Timeline / LogStream`）
- [ ] 验收：断开 gateway 30s 再恢复，界面无状态漂移；刷新页面状态 100% 一致

### 1.4 明确不做（M0）

启动/停止按钮、配置编辑、处方动作、历史统计、通知、向导 —— 一律留到后续里程碑。

---

## 2. 后续里程碑（摘要，细节见 `DESIGN.md §10`）

| 里程碑 | 内容 | 关键验收 |
|---|---|---|
| M1 | 启动/停止（幂等 + 回执）、处方动作、错误分类器 | 「点了没反应」类问题为 0；每个错误都有可点动作 |
| M2 | `x-ui` 命名空间 + FormSchema + 通用表单 + 预设 + 需重启批次 | 不改 yaml 能改任意参数；改名字段零前端改动 |
| M3 | Routine 预设 + 三步向导 + 历史统计 + 按需通知 | 新用户 0 → 开跑 ≤ 3 次点击 |
| M4 | 时间轴拖拽、Tauri 托盘、多机 relay、i18n | 手机可看进度；拖拽改期可撤销 |

---

## 3. 待决策问题（实现前先定，影响契约）

| # | 问题 | 选项 | 建议 |
|---|---|---|---|
| 1 | 事件回执传输 | (a) NDJSON 文件 tail ｜ (b) `multiprocessing.Queue` 直连 | **(a)**：崩溃可恢复、可重放、gateway 可独立重启；代价是毫秒级延迟（可接受） |
| 2 | gateway 与 OAS server 的关系 | (a) 独立进程 ｜ (b) 挂进现有 `module/server/app.py` | **(a)** 起步；稳定后再考虑合并成单端口 |
| 3 | 配置写入的落点 | (a) 直接改 `config/*.json`（与 OASX 同源）｜ (b) 走现有 PUT 路由 | **(b)** 优先（保证引擎热加载一致），失败再降级到 (a) |
| 4 | 前端框架 | Svelte 5 ｜ Vue 3 ｜ Solid | **Svelte 5**（体积小、无运行时依赖）；若团队只熟 Vue 则 Vue 3，**不要 Flutter** |
| 5 | 截图按需取的路径 | `log/error/<ts>/` vs `log/` 当天的 png | 统一封装 `GET /api/accounts/{id}/screenshot?span=`，内部两处都查 |
| 6 | `x-ui` 命名空间键名 | `x-ui` ｜ `gui` | **`x-ui`**（避开现有 `gui.yaml` 语义） |
| 7 | 账号 id | 沿用 `config/<name>.json` stem ｜ 新 UUID | **沿用 stem**（迁移零成本，重命名时迁移事件目录） |

---

## 4. 第一天接手 Checklist

```bash
# 1. 看原型（无需任何依赖）
open ../prototype/cockpit.html          # macOS
xdg-open ../prototype/cockpit.html      # Linux
start ../prototype\cockpit.html        # Windows

# 2. 核对引擎现状（有新问题时）
cd <你的 OAS 仓库>
grep -n "get_schedule_data" -A 30 module/config/config.py
grep -n "YYS-await-patch" -A 3 module/server/script_router.py

# 3. 建 gateway 骨架
mkdir -p gateway/{api,engine,domain} web
python -m venv .venv && . .venv/bin/activate
pip install fastapi==0.104.1 uvicorn==0.38.0 pydantic==2.10.0 watchfiles
```

环境备忘：
- OAS 本体是 **Python 3.10 / Windows 优先**（`requirements.txt` 已锁版本），gateway 尽量贴同一套依赖，避免用户多装一套环境。
- 引擎会在 `import module.logger` 时 `os.chdir` 到仓库根 —— gateway 若复用同一个包，注意工作目录。
- 事件目录、SQLite 都放在 `log/` 下（已被 `.gitignore` 覆盖，不进仓库）。

---

## 5. 验收指标（上线后自测 + 找 5 个真实用户）

| 指标 | 目标 | 现状（OASX） |
|---|---|---|
| 首次运行点击次数 | ≤ 3 | 建配置→勾任务→调参数→设时间→启动（≥12） |
| 「为什么没在跑」定位时间 | ≤ 10s | 翻日志 ≥ 2min |
| 改任意参数点击次数 | ≤ 4（含保存） | 靠记忆找组 + 手改，常需重启 |
| 断线/刷新后状态漂移 | 0 | 常见（UI 自行推断） |
| 需要读日志才能处理的问题占比 | < 20% | 几乎 100% |

---

## 6. 风险与缓解（实现阶段）

| 风险 | 缓解 |
|---|---|
| 事件量过大（截图 0.3s/张） | 截图不进事件流；`task.step` 降频；NDJSON 按天分文件 + 14 天清理 |
| 与 OASX 抢同一个子进程 | 用 `log/.queue_state.json` 的执行权做「接管/交还」开关，同一时刻只有一方启动子进程 |
| `args.json` 是构建产物，可能被重新生成 | `x-ui` 写在 `argument.yaml`（源头），生成器透传；gateway 只读产物 |
| 前端工程被要求「也要能改任务逻辑」 | 明确边界：前端只做控制面与观测，任务逻辑永远在 `tasks/**` |
| 用户嫌「又一个新 UI」 | 共存 + 一键回退：删 `gateway/ web/` 即回到 OASX，配置零迁移 |