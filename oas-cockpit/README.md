# OAS Cockpit

OASX 的替代方案：**架构设计 + 交互规范 + 可交互原型 + 实现契约**。自包含，换设备也能直接接手。

- 基线：`refreshcoder/OnmyojiAutoScript` @ `local-patches` 分支 `0c7bd68`（自维护 fork）
- 引擎侧改动预算：**3 个文件、纯新增、可一键回退**
- 目标读数：首次运行 ≤ **3 次点击**；「为什么它没在跑」定位 ≤ **10 秒**

> 一句话主张：别再把 OAS 的内部数据结构搬到界面上。只给用户三件事 ——
> **它在干什么（状态机 + 时间轴）· 我要改什么（schema 表单）· 出事了点哪里（处方）**，其余交给事件流。

---

## 目录地图

```
oas-cockpit/
├─ README.md                  ← 你在这里：地图 + 上手 + 边界
├─ docs/
│  ├─ DESIGN.md               为什么这么做：现状解剖（带代码证据）、概念模型、状态机、
│  │                          事件流架构、扩展机制、改造点、里程碑、反模式
│  ├─ UI-SPEC.md              怎么做：设计令牌、三层信息结构、组件规则、状态/反馈/文案规范、
│  │                          无障碍、响应式、组件契约、自测记录
│  └─ TASKS.md                从哪继续：M0 任务拆解、待决策问题、接手 checklist、验收指标、风险
├─ reference/
│  ├─ oas-baseline.md         OAS 现状事实清单（文件:行号）、接口全景、3 处最小改造的具体写法
│  ├─ event-contract.md       实现用唯一事实来源：事件信封/类型/错误码、WS 快照增量、REST 表、FormSchema
│  └─ snapshots/              OAS 配置 schema 快照（task.yaml / gui.yaml / menu.json / args 样例 + 57 组名）
├─ prototype/
│  └─ cockpit.html            单文件可交互原型 v2（零构建、假数据、hash 路由）
└─ shots/                     11 张视觉基线（由原型生成）
```

**按需阅读**：定方向看 `docs/DESIGN.md` → 画界面看 `docs/UI-SPEC.md` → 写代码看 `reference/event-contract.md` → 排期看 `docs/TASKS.md`。

---

## 3 分钟上手

```bash
open prototype/cockpit.html            # macOS
xdg-open prototype/cockpit.html        # Linux
start prototype\cockpit.html           # Windows
```

深链（可直接刷新、可贴给别人）：

| 链接 | 看什么 |
|---|---|
| `#/wall` | 账号墙：多账号一屏、24h 迷你条、批量、按状态筛选 |
| `#/a/datengu/overview` | 概览：现在在做什么 / 接下来 / 有没有卡住 |
| `#/a/xiaoB/overview` | **需处理态 + 处方卡片**（点状态徽标看「为什么它没在跑」） |
| `#/a/datengu/timeline` | 时间轴：6h/12h/18h、拖拽改期、点色块跳日志 |
| `#/a/datengu/logs` | 日志：按任务分组、搜索高亮、`j/k/Enter`、上下文 + span |
| `#/a/datengu/config` | 配置：搜索、预设、需重启批次、依赖置灰、就地校验 |
| `#/wizard` | 三步向导（选模拟器 → 起名 → 选方案） |

值得试的 6 个动作：

1. `⌘K` / `Ctrl+K` / `/` —— 命令面板（动词开头；无命中时自动退化为"在日志/配置中搜索"）
2. 点账号页**状态徽标** —— 最近 5 次状态迁移（含 `by: 你/调度器/引擎` 与原因）
3. 大天狗 → **暂停**（可撤销）→ **开始** —— 走 `PREPARING → RUNNING`，日志同步追加
4. 时间轴上**拖拽**虚线「计划」块 —— 5 分钟吸附，松手即生效 + 撤销 toast
5. 配置点「**省电**」预设、再改「战斗截图间隔」—— 出现「需重启」批次条
6. 命令面板 → 「**模拟引擎断线**」—— 顶部横幅 + 所有写操作置灰（快照态）

---

## 结论摘要（三个决定，其余都是推论）

1. **概念从 5 个压到 3 个**：配置文件 / 实例 / 任务 / 参数组 / 调度 → **账号 / 方案 / 运行**。任务列表降级为时间轴的数据源，不再作为管理单元。
2. **服务端权威 + 事件流**：UI 不推断状态，一切来自 `state.changed` 等事件；NDJSON 落盘 + WS 快照/增量/`last_seq` 续传。结构上消灭"点了没反应 / 状态漂移"。
3. **schema 驱动**：`args.json` 加 `x-ui`（help/unit/depends_on/requires_restart/presets）→ 通用表单渲染器，**加任务零前端改动**。

引擎侧只增不改（`logger.py` / `script.py` / `config.py` 各一处埋点），`tasks/**` 与调度逻辑不动；删掉 `gateway/ web/` 即回到 OASX，配置零迁移。

---

## 边界（别误会）

- 原型只证明**交互契约**，不证明后端：WS 事件流、虚拟滚动、真实截图、拖拽的触屏降级、多机/权限均未实现。
- 本仓库**不含 OAS 源码**；`reference/` 里只有事实清单与少量 schema 快照，引用行号以基线提交为准。
- 引擎改动详细写法在 `reference/oas-baseline.md §6`；里程碑与验收在 `docs/TASKS.md`。