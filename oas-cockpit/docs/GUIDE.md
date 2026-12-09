# 部署与使用指南

> 本文是**从零到日常操作的单一入口**：装好、跑起来、每个界面怎么用。
> 对接细节（三接触点 / 能力探测 / 上游同步 / CI）见 `DEPLOY.md`，这里只给链接不重复。

---

## 0. 这是什么

**OAS Cockpit** 是 [OnmyojiAutoScript](https://github.com/refreshcoder/OnmyojiAutoScript)（下称 OAS）的替代 WebUI。

三个进程，边界清晰，只通过文件和 HTTP 通信，不 import 彼此的包：

```
┌─────────────────────┐  NDJSON 文件   ┌──────────────┐   WS + HTTP   ┌──────────┐
│  OAS 引擎            │ ────────────▶ │  gateway      │ ────────────▶ │  浏览器   │
│  Docker, Python 3.10 │  (log/events) │  宿主, :8765  │               │  Svelte 5 │
│  ← tap 经 PYTHONPATH │               │  Python 3.11+ │               │          │
│     零侵入注入        │ ◀──────────── │  (写命令/配置) │ ◀──────────── │          │
└─────────────────────┘  HTTP(热加载)  └──────────────┘   REST/WS     └──────────┘
```

三个核心概念：

| 概念 | 是什么 | 在 OAS 里对应 |
|---|---|---|
| **账号** | 一个独立运行的模拟器 + 游戏客户端 | `vendor/oas/config/<名字>.json` |
| **方案** | 该账号跑哪些任务、什么时间跑 | 同一个 json 里的 Scheduler / 任务开关 |
| **运行** | 某次启动到停止的实际过程 | 事件流里的 `run`，带递增 `seq` |

设计原则：**服务端权威 + 事件流**。前端永远只显示 gateway 算好的投影，
不自行推断状态 —— 所以断线重连、刷新页面，状态不会漂移。

**前置条件**：

| 工具 | 版本 | 用途 |
|---|---|---|
| git | — | 拉代码（submodule 是公开 fork，**不需要配 PAT**） |
| Python | 3.11+ | gateway（自带 venv，不污染系统） |
| Node | 18+ | 前端构建 |
| Docker | — | 跑 OAS 本体（它要 Python 3.10，宿主机通常不是） |

---

## 一、部署

### 1.1 获取代码

```bash
git clone --recurse-submodules git@github.com:refreshcoder/oas-gate.git
cd oas-gate
./scripts/bootstrap.sh
```

已经是普通 clone 的话补一句 `git submodule update --init --recursive`。

`bootstrap.sh` 做四件事（幂等，重复跑无害）：

1. 检出 submodule（锁定 commit，`scripts/oas-version.txt` 可校验）
2. 给 submodule 设 skip-worktree（OAS 运行时会改写 `config/template.json`，不挡住你 git）
3. 建 `gateway/.venv` 并装依赖
4. 检查 docker（没有会提示，只做前端/gateway 开发可忽略）

### 1.2 跑 OAS 引擎

**场景 A：Docker（推荐）**

```bash
./scripts/oas-docker.sh build        # 首次构建镜像
./scripts/oas-docker.sh run datengu   # 启动账号 datengu
./scripts/oas-docker.sh shell         # 需要进容器排查时
```

要点：

- 容器与宿主**共享 `vendor/oas` 目录**（rw），日志、事件文件自然落到宿主机，gateway 直接读
- tap 通过 `PYTHONPATH=/opt/oas-tap` 挂进容器，**不改 OAS 一行源码**
- 启动入口是 `gateway/engine/oas_runner.py`（挂载为 `/opt/oas_runner.py`），不是 `script.py`：
  OAS 的 `script.py __main__` 写死了 `Script("oas1")`，命令行传账号名会被静默忽略

**场景 B：宿主机直跑**（已有能跑 OAS 的 Python 3.10 环境）

```bash
cd vendor/oas
PYTHONPATH=/path/to/oas-tap OAS_ACCOUNT=datengu OAS_TAP=1 \
  python3 /path/to/oas-gate/gateway/engine/oas_runner.py datengu
```

### 1.3 起服务

**开发模式**（两个进程，前端热更新）：

```bash
./scripts/dev.sh
#   前端  http://localhost:3999/   （/api 代理到 gateway，远程访问不弹「与引擎断开」）
#   API   http://localhost:8765/api/accounts
#   Ctrl+C 一起停
```

**生产模式**（单进程，gateway 直接伺服前端产物）：

```bash
cd web && npm run build && cd ..     # 产出 web/dist
cd gateway && .venv/bin/python main.py
#  访问 http://<host>:8765/app/     （gateway 检测到 dist 自动 mount）
```

没构建 `dist` 时不会静默 404：`/` 返回带构建命令的 JSON，`/app/` 返回 503 + 同样提示。

### 1.4 环境变量

| 变量 | 默认 | 不设的后果 |
|---|---|---|
| `OAS_ROOT` | `dev.sh` 设为 `<仓库>/vendor/oas` | schema / 配置页 / 进程管理 / 截图全部失效 |
| `OAS_EVENT_ROOT` | `$OAS_ROOT/log/events` | gateway 找不到事件文件，账号永远「空闲」 |
| `OAS_PYTHON` | `python3` | 能启动 OAS 的解释器不叫 python3 时，启停按钮置灰 |
| `OAS_SERVER_URL` | 空 | 配置修改落盘但**不热加载**（需重启 OAS 生效） |
| `GATEWAY_PORT` / `WEB_PORT` | 8765 / 3999 | — |
| `OAS_RETENTION_DAYS` | 30 | 事件与 NDJSON 保留天数；gateway 每 6h 清理一次。默认 30 是为了不缩短 AI 归因窗口，别调小于 30（见 `DEPLOY.md §11`） |
| `OAS_TZ` | 系统本地时区 | 统计口径时区（「今天」从这里的 00:00 算）。gateway 跑在 UTC 容器里时**必须**设成 `Asia/Shanghai`，否则日报整体偏 8 小时 |
| `AI_API_KEY` | 空 | AI 托管整体关闭（不报错） |
| `AI_MODE` | `report`（只建议） | `auto` 才会真的执行动作 |
| `AI_MODEL` / `AI_BASE_URL` | `deepseek-chat` / `https://api.deepseek.com` | — |
| `AI_DAILY_LIMIT` | 20 | 防失控限额 |

### 1.5 部署验证清单

按顺序 curl，全绿再继续：

```bash
# 1) gateway 活着
curl -s http://localhost:8765/api/accounts | head -c 200

# 2) 发现了你的账号（从 vendor/oas/config/*.json 自动扫，template/deploy* 除外）
curl -s http://localhost:8765/api/accounts | grep -o '"id":"[^"]*"'

# 3) 事件在流动（跑过一次任务后应有内容）
curl -s "http://localhost:8765/api/accounts/<id>/events?limit=5"

# 4) 配置 schema 可读（字段 + 当前值，来自 OAS 活模型）
curl -s "http://localhost:8765/api/accounts/<id>/schema" -o /dev/null -w "%{http_code}\n"

# 5) 能力探测（决定哪些按钮可用）
curl -s http://localhost:8765/api/env
```

### 1.6 升级

```bash
git pull
git submodule update --init --recursive
./scripts/check-oas-version.sh          # ✓ OAS @ <commit> 表示指针一致
./scripts/bootstrap.sh                  # 幂等补依赖
```

OAS 上游（nearaura）有更新时：`./scripts/sync-upstream.sh --check` 先看差异，
`--push` 执行同步。细节见 `DEPLOY.md §9`。

### 1.7 排障表

| 症状 | 原因 | 修法 |
|---|---|---|
| 打开就弹「与引擎断开」 | 前端直连了 `hostname:8765` 而网关没暴露 | 用 dev.sh（3999 有 /api 代理）或生产模式走 8765/app/ |
| 配置页 503 / 全空 | `OAS_ROOT` 没设 | `export OAS_ROOT=<仓库>/vendor/oas` |
| 启停/重连按钮全灰 | 能力探测没拿到 `process`（找不到可用解释器） | 设 `OAS_PYTHON`，或看 `DEPLOY.md §8`；**置灰是有 tooltip 说明原因的** |
| 日志页空 | tap 没注入（没用 oas-docker.sh / 没设 PYTHONPATH+OAS_TAP） | 按 §1.2 跑；页面只收实时事件，开引擎后进来 |
| submodule 检出失败 | 网络或将来改私有 | 公开仓库匿名 HTTPS 即可；改私有后的 PAT 配法见 `DEPLOY.md §10` |
| 账号列表空 | 正常 —— 没有任何演示数据 | 走向导创建，或先用 OAS 自带方式建一个 config |
| 时间轴的时间与 OASX 差几小时 / 日期整体偏一天 | gateway 宿主与 OAS 容器的**时区不一致**。OAS 的 `next_run` 是不带时区的本地时间字符串 | 让两边时区一致：`docker run -e TZ=Asia/Shanghai ...`，宿主也设同一时区。gateway 无法自动纠正——它拿到的字符串本身没有时区信息 |

---

## 二、使用

### 2.0 首次上手

访问 `http://localhost:3999/#/wizard`（空状态页也有「用向导创建」按钮）。

向导三步：**① 选模拟器**（探测失败可手填 ADB 地址，不进死路）→ **② 起个名**
→ **③ 选方案**（右侧实时显示预计耗时，这是唯一决策依据）。

创建的账号 = `vendor/oas/config/<名字>.json`，从 template 派生。之后可以在
OAS 任何工具里看到同一份配置 —— **单一数据源，没有迁移**。

### 2.1 账号墙 `#/wall`

每张卡片显示：状态（空闲 / 排队 / 战斗中 / 需处理…）、当前任务、健康摘要。
顶栏三个计数可点过滤：**运行中 / 排队 / 需要你处理**。

### 2.2 概览 `#/a/:id/overview`

**左列 —— 回答「现在在干什么」**：

- 现在在做什么：任务名 + 当前步骤 + 进度条（数据来自 `task.started/step/finished`）
- 接下来做什么：下一个计划任务和预计时间

**右列 —— 健康（5 行，只算真有的，不编数）**：

| 行 | 数据来源 | 无数据时 |
|---|---|---|
| 游戏连接 | 引擎报的前台包名；退到桌面 = 未运行 | `—` |
| 模拟器响应 | 黑屏/adb 超时告警，**只看最近 10 分钟**（历史异常不挂吓人） | `—` |
| 今日成功率 | 当天 ok /（ok + fail），自然日 00:00 切分 | `—` |
| 今日完成 | 当天 task.finished 条数（含 skip/abort/unknown） | `0 项` |
| 上次失败 | 最近一次错误的分类名 + 相对时间 | `—` |

状态迁移（最近 5 次）：如 `07:52 RUNNING → NEEDS_HUMAN · by engine`。

**处方卡片**（有错误时出现）：

- 标题 + **人话描述**：现象 + 原因 + 影响，例如
  「任务 Orochi 连续失败 3 次，引擎已主动停下。『继续』从断点重试，『跳过』放弃本次任务。」
- 候选动作按错误类型给：**看截图 / 继续 / 跳过本次**（HUMAN_TAKEOVER）、
  **重连模拟器**（EMULATOR_UNREACHABLE）等
- **归因按钮**（第 4 个，紫色虚线）：历史统计同一错误码下哪个动作真的修好了，
  如「上次『继续』修好了（4/4 次）」。判定不是看动作执行成功，而是
  **执行后 30 分钟内同一错误不再复发**；样本 <3 次不显示
- 按钮置灰 = 当前环境执行不了（如无 process 能力），悬停可见原因，**不隐藏** ——
  你需要知道正常情况下该点哪个

### 2.3 时间轴 `#/a/:id/timeline`

- 窗口 6 / 12 / 18 小时（18h 固定 06:00–24:00，其余以当前时刻为中心）
- 红色 **now 线**；若当前时刻在窗外（如凌晨看 18h 视图），右上角出现
  **「→ 回到当前」**，点了切回 6h
- 窗口外的任务不丢：上方有「→ 今日凌晨 N 项」「→ 之后 N 项」跳转
- 计划只有**时刻**没有时长（引擎不提供），所以是时间点标记而非色块；
  点任一行可在日志中定位该任务

### 2.4 日志 `#/a/:id/logs`

两种视图切换（segmented control）：

- **按时间**：传统流水，搜索 + 级别过滤 + 跟随
- **按任务**：同一任务的日志聚合成组，组头显示 **错误数徽章 / 警告徽章 / 总条数 /
  时间跨度**，有错的组排最前 —— 排障时先看「哪个任务有问题」，再展开细节

注意：页面显示的是**实时事件流**（连接后开始的），要完整历史去「历史」页。

### 2.5 配置 `#/a/:id/config`

- **常用组置顶**（7 个高频字段：调度开关 / 下次运行 / 模拟器地址 / 截图方式 /
  两个截图间隔 / 队列空策略），其余 170+ 组默认折叠、可搜
- 黄色 **「需重启」** 标记的字段改完不会立即生效，页面底部会列出
  **「N 项改动等待重启后生效」**，让你一次性决策
- 顶部预设按钮 + **原始 JSON** 兜底（改什么都行）
- 配了 `OAS_SERVER_URL` 时写操作走 OAS 热加载，**改完立即生效**；
  没配则只读降级（能看不能写，原因显示在页面上）

### 2.6 历史 `#/a/:id/history`

- 近 7 天按任务的成功率（三色条 + 平均耗时 + 次数）
- **导出周报 CSV**（带 BOM，Excel 打开不乱码）

### 2.7 截图与通知

- **截图查看器**：处方卡片点「看截图」，`GET /api/accounts/{id}/screenshot?span=`
  统一封装 —— error 目录和当天 log 目录两处都查，按时间倒序可翻
- **通知抽屉**（顶栏 🔔）：需要你处理的事件持久化落库（重启 gateway 不丢），
  支持全部已读；未读数显示在图标上

### 2.8 键盘操作

| 键 | 动作 |
|---|---|
| `⌘K` / `Ctrl+K` 或 `/` | 命令面板（万能入口：跳转 / 搜索 / 动作） |
| `1` – `5` | 切换概览 / 时间轴 / 日志 / 配置 / 历史 |
| `g` 然后 `w` | 回账号墙 |
| `s` | 启动 / 暂停当前账号 |
| `f` | 切换日志跟随 |
| `e` | 只看出错日志 |
| `⌘F` | 聚焦搜索框 |
| `Esc` | 关闭浮层 / 退一层 |
| `?` | 快捷键表 |
| `⌘⇧D` | **调试面板**（开发者向，不进菜单）：原始事件流最近 200 条，可暂停 / 过滤 / 复制 |

### 2.9 AI 托管（可选）

**面板入口**：顶栏右侧「AI 未启用 / 仅建议 / 自动执行」→ 打开设置面板：

- 填 API Key（保存后写 `gateway/ai-settings.json`，0600；接口只返回掩码）
- 选模式：仅建议（默认，不执行）/ 自动执行
- 改模型、接口地址、每账号每日额度
- 看每个账号今日已用额度（跨天自动重置）
- 保存即热更新，不需要重启 gateway

环境变量仍然有效（无设置文件时作为初始值）：

```bash
export AI_API_KEY=sk-...      # 设了才启用
export AI_MODE=auto           # 不设默认 report
```

- **触发**：出现需人工处理的错误（如 HUMAN_TAKEOVER）时，AI 根据错误 + 历史决策
- **report**：只在概览页给建议卡片，人确认才执行；**auto**：直接执行并留
  `ai.executed` 事件可回溯
- 限额默认 20 次/天；**文本能判断就不拉截图**，只有看图才能定位时才取截图
- 边界（如实说明）：尚未用真实 API key 做过端到端全流程验证

### 2.9.1 界面兜底翻译

OAS 官方 `zh_CN.xml` 覆盖不全（实测 1277 个配置字段里 511 个仍是英文，
`Delay Date` / `Float Time` 各出现 53 次）。界面按三层兜底：

| 层 | 内容 | 是否离线 |
|---|---|---|
| 1 | OAS 官方词典（`zh_CN.xml`，精确 + 大小写不敏感） | 是 |
| 2 | 内置术语表（短语 + 单词组合，覆盖配置字段名与任务名） | 是 |
| 3 | AI 补全（一次性翻译长尾，落盘 `gateway/i18n-cache.json` 后复用） | 需要 AI Key |

- 配置页字段名/分组名、任务名、日报里的任务名与错误码都走这套；
- 枚举值（`ADB` / `scrcpy` / `DroidCast_raw`）**不翻译**，避免被拆成怪词；
- 补全长尾（可选，一次性）：`curl -X POST localhost:8765/api/i18n/fill`，
  结果落盘 `gateway/i18n-cache.json` 后复用，不再产生费用；面板不提供入口。

### 2.10 移动端

<820px 布局自动切换单列，可触摸滚动；时间轴标签防重叠会翻转。

### 2.11 动作语义（7 + 1 个处方动作）

| 动作 | 实际执行 |
|---|---|
| 继续 `resume` / 重试 `retry` / 重连 `reconnect` / 重启游戏 / 重启模拟器 / 打开模拟器 | **restart**（重启引擎进程） |
| 跳过本次 `skip` / 今天停用 `stop_today` | **stop**（停止，改下次计划） |
| 看截图 `view_screenshot` | 不执行引擎操作，只打开查看器 |

所有动作幂等：重复点击返回 202 不会启动两次。

---

## 三、运维参考

### 3.1 测试

本地与 CI **同一条命令**：

```bash
./scripts/test-all.sh           # 全部（当前 21 项）
./scripts/test-all.sh gateway   # 只跑某一组：gateway / tap / web / scripts
```

### 3.2 备份范围

| 东西 | 价值 | 建议 |
|---|---|---|
| `vendor/oas/config/*.json` | **你的全部账号与方案** | 必备 |
| `log/events/`（NDJSON） | 历史事件 | 可备份；丢了历史页/归因重来 |
| `gateway/engine/cockpit.db` | 通知/事件缓存 | 可从 NDJSON 重建，低优先 |

### 3.3 磁盘上限

事件默认保留 **30 天**，gateway 启动时跑一次清理、之后每 6 小时一次，
覆盖 tap 的事件目录、gateway 镜像目录和 SQLite `events` 表。
SQLite 已切 WAL（读写不互相阻塞）。用 `OAS_RETENTION_DAYS` 可调。

细节与四条安全约束（尤其是「只删 `*.ndjson`、绝不碰 `seq`」）见 `DEPLOY.md §11`。

### 3.4 已知边界（诚实清单）

- 未做过**真实对局**的端到端验证 —— 所有验证基于 Docker + 日志回放
- AI 托管未用真实 key 全流程测过（fake 端点测过判定链路）
- nightly 冒烟已关（私有仓库 Actions 有限额），需要时在 Actions 页手动触发
- 时间轴计划无时长（引擎不提供）；毫秒级截图延迟未采集（健康面板用黑屏告警代替）

---

*相关文档：`README.md`（总览）· `docs/DEPLOY.md`（对接细节）·
`docs/DESIGN.md`（为什么这么做）· `docs/UI-SPEC.md`（交互规范）*
