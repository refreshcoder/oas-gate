# OAS Cockpit

给 [OnmyojiAutoScript](https://github.com/refreshcoder/OnmyojiAutoScript) 换一个界面。

OAS 本身很能打，但它的 WebUI 把**内部数据结构**直接摊在你面前。Cockpit 只回答三个问题：

- **它在干什么？** 状态机 + 时间轴
- **我要改什么？** schema 驱动表单（770 个字段自动成表）
- **出事了点哪里？** 处方卡片 —— 错误码 + 候选动作 + 截图

其余交给事件流。

> **对 OAS 零侵入**：不改 OAS 一行代码。埋点靠 `sitecustomize.py` 从 `PYTHONPATH` 注入。
>
> 依赖的是自己维护的 fork（[`refreshcoder/OnmyojiAutoScript`](https://github.com/refreshcoder/OnmyojiAutoScript)）
> 的 `local-patches` 分支，含上游未合入的修复（弹窗卡死、登录徽章、息屏唤醒等）。

---

## 给第三方 agent 的入口

- [AGENTS.md](AGENTS.md)：操作契约、安全红线、完成标准
- [docs/agent/manifest.json](docs/agent/manifest.json)：机器可读清单（组件/端口/环境/健康检查）
- `./scripts/doctor.sh --json` / `status.sh --json` / `smoke.sh --json`：自检、状态、只读验收

## 现在是什么状态

**已完成并在真实 OAS 上跑通**（Docker + Python 3.10）：

```
真实 OAS 容器 → oas-tap → NDJSON → gateway → WebSocket → 浏览器
```

| 模块 | 说明 | 规模 |
|---|---|---|
| `oas-tap/` | 零侵入埋点，产出事件 | ~1.1k 行 |
| `gateway/` | FastAPI + SQLite，事件投影与命令 | ~4.2k 行 |
| `web/` | Svelte 5 界面 | ~3.5k 行 |
| 测试 | 19 个套件 | 130+ 断言 |

已实现：账号墙 / 概览 / 时间轴 / 日志 / 配置 / 历史 / 首次运行向导、命令面板、通知、AI 托管。

**没做的**：没有在真实模拟器上跑过完整对局（见文末「诚实的边界」）。

---

## 快速开始

### 0. 前置

- Docker（OAS 要 Python 3.10，宿主通常不是）
- Python 3.11+（跑 gateway）
- Node 18+

### 1. 拉代码

```bash
git clone --recurse-submodules <本仓库>
cd oas-cockpit
./scripts/bootstrap.sh          # submodule + gateway venv + web 依赖
```

已经是普通 clone 的话：

```bash
git submodule update --init --recursive
```

> 📖 **完整部署与使用手册**：`oas-cockpit/docs/GUIDE.md`（从零安装到每个界面的操作说明）

> 首次启动时账号列表是**空的**——账号从你自己的 OAS `config/*.json` 自动发现。
> 空状态页有「用向导创建」按钮，也可以先用 OAS 自己建一个。

项目**没有任何演示数据**。看到的每个账号、每条事件都来自真实 OAS。

### 2. 构建 OAS 镜像（首次）

```bash
./scripts/oas-docker.sh build
```

### 3. 跑起来

三个终端：

```bash
# 1) 启动一个 OAS 账号
./scripts/oas-docker.sh run <你的账号名>

# 2) gateway
cd gateway && export OAS_ROOT=$PWD/../vendor/oas \
  OAS_EVENT_ROOT=$OAS_ROOT/log/events && .venv/bin/python main.py

# 3) 前端
cd web && npm run dev
```

打开 <http://localhost:3999>。

或者一条命令（gateway + 前端）：

```bash
./scripts/dev.sh
```

---

## 配置

| 变量 | 作用 | 默认 |
|---|---|---|
| `OAS_ROOT` | OAS 仓库路径（**必填**） | — |
| `OAS_EVENT_ROOT` | 事件目录 | `$OAS_ROOT/log/events` |
| `OAS_PYTHON` | 跑 OAS 的解释器 | `python3` |
| `OAS_SERVER_URL` | OAS 的 WebUI，用于配置热加载 | 不设则直接写文件 |
| `OAS_CONTAINER_ROOT` | 容器内 OAS 路径，用于截图路径映射 | `/app/OnmyojiAutoScript` |
| `AI_API_KEY` | 启用 AI 托管 | 不设则关闭 |
| `AI_MODE` | `report`（只建议）/ `auto`（自动执行） | `report` |
| `AI_MODEL` | 模型名 | `deepseek-chat` |

完整说明见 [`docs/DEPLOY.md`](oas-cockpit/docs/DEPLOY.md)。

### 环境探测

gateway 启动时会**真实探测**本机能力，前端据此隐藏点不动的按钮：

```bash
curl -s localhost:8765/api/env | python3 -m json.tool
```

```json
{
  "capabilities": ["config_write", "screenshot", "accounts_create"],
  "checks": {
    "process": {"ok": false, "reason": "python3 缺少 OAS 依赖：rich,cv2,pydantic"}
  }
}
```

没有 `process` 就说明这台机器点不启停 —— 界面就不显示那些按钮，而不是让你点了才失败。

---

## 三个核心设计

### 1. 零侵入埋点

`sitecustomize.py` 通过 `PYTHONPATH` 注入，patch 两个点：

```python
logging.Logger._log              # 从日志提取任务边界/步骤/错误
multiprocessing.queues.Queue.put # 拦截 schedule 上报
```

OAS 源码一行不改。关掉就恢复原样。

### 2. 事件流是唯一真相源

所有界面状态都由事件驱动，前端**从不本地推断**：

```
state.changed / task.started / task.finished / task.step
schedule.changed / error / action.result / config.changed
```

命令接口一律返 `202 已受理`，真正的成败等 `action.result`。

### 3. OAS 给不了的不编

OAS 不提供任务时长。时间轴因此**只用时间点标记，不画宽度色块** —— 画成色块就是在撒谎。

---

## AI 托管（可选）

开启后：**出现 OAS 无法自恢复的错误时，由 AI 判定并处置**。

四条安全约束：

| 约束 | 实现 |
|---|---|
| 只能从现成动作里选 | 输出必须是该错误的 `actions[]` ∩ 可执行动作，否则丢弃 |
| OAS 自恢复失败才触发 | 同账号同码 10 分钟内 ≥2 次 |
| 失败退回人工 | 超时/超额度/非法输出 → `NEEDS_HUMAN` |
| 限额 + 默认只报告 | 20 次/天，`AI_MODE=report` 只给建议 |

**按需看图**：默认只发文本。只有当模型说"看不清"、或错误码是 `UNKNOWN_SCREEN`、
或文本无线索时，才拉出错截图（最多 3 张）。

**入口在面板里**：顶栏「AI 未启用」→ 填 API Key → 选「仅建议 / 自动执行」→ 保存，
立即生效（写 `gateway/ai-settings.json`，0600，已 gitignore，接口只回掩码）。
也可以继续用环境变量，面板保存后以面板为准。

```bash
export AI_API_KEY=sk-...
export AI_MODE=auto        # 想让它真执行的话
```

---

## 界面

| 路由 | 内容 |
|---|---|
| `#/wall` | 账号墙 |
| `#/a/:id/overview` | 概览：在干什么 + 处方卡片 + AI 决策 |
| `#/a/:id/timeline` | 时间轴 + 计划明细 |
| `#/a/:id/logs` | 日志 |
| `#/a/:id/config` | 配置（770 字段，带需重启标记） |
| `#/a/:id/history` | 历史：成功率 / 平均耗时 / CSV 导出 |
| `#/wizard` | 首次运行向导 |

快捷键：`⌘K`/`Ctrl+K` 命令面板、`?` 快捷键表、`1`–`5` 切 tab、`Esc` 关闭浮层。

响应式：≥1200 / 820–1200 / <820 三档，移动端可触摸滚动。

---

## 测试

```bash
cd gateway && for f in tests_*.py; do .venv/bin/python $f; done
cd oas-tap && python3 tests/test_parsers.py
cd web && ./tests/run.sh
./scripts/tests-submodule-ignore.sh
```

---

## 目录

```
.
├─ gateway/          FastAPI 服务：事件投影、命令、表单 schema、AI 托管
├─ web/              Svelte 5 前端
├─ oas-tap/          零侵入埋点（PYTHONPATH 注入）
├─ scripts/          bootstrap / dev / docker / 版本检查
├─ vendor/oas/        OAS submodule（自身 fork 的 local-patches @ 0c7bd68）
└─ oas-cockpit/      设计文档
   ├─ docs/DESIGN.md        为什么这么做
   ├─ docs/UI-SPEC.md       交互规范
   ├─ docs/IMPLEMENTATION.md 实现记录（含踩坑）
   └─ docs/DEPLOY.md        部署与对接
```

---

## 诚实的边界

这份代码经过真实 OAS 容器验证，但有几件事**没有**验证过，请知悉：

- **没有在真实模拟器上跑过完整对局。** 所有"任务运行中"的状态都是事件投影。
  进程管理、截图路径、任务配对都验证过链路，但没跑过一整天。
- **AI 托管没有用真实 API key 跑过。** 全部是假端点。判定质量和成本未知。
- **Docker 场景下界面启停按钮不生效。** `ProcManager` 用 `subprocess`，
  要求 gateway 和 OAS 同机同环境。OAS 在容器、gateway 在宿主时点不动
  （已用环境探测隐藏按钮）。
- 截图给 AI 看的效果用纯色 PNG 验证的，不是真实游戏画面。

## License

MIT
