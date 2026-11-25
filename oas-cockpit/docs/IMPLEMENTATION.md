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
