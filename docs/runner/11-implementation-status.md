# Runner 实施状态

> 更新：2026-12-24

## 已完成

### Phase 0：控制面/数据面拆分

- Runner 作为独立进程 `python -m runner.service` 运行；
- OAS server 默认关闭（`OAS_SUPERVISED=0`、`OAS_ENABLED=0`）；
- Gateway 只提供控制 API 和 UI；
- SQLite 保存控制、账号、事件、动作、审批和请求状态。

### Phase 1：观察模式

- ADB raw 截图，12 字节 header 校验、长度校验、黑帧拒绝；
- `DeviceActor` 对同一 serial 串行化操作；
- OAS 页面模板和 ROI 直接导入，不做二次校准；
- 支持 OpenCV 归一化模板匹配；无 OpenCV 时退回固定 ROI 的 Pillow 匹配；
- 页面规则支持 `required`、`any_of`、`priority`；
- 新增 OAS 导入器 `python -m runner.import_oas`，从
  `assets.py`/`default_pages.py` 直接导入页面和素材；
- `GET /api/runner/accounts/{aid}/screenshot` 只读最新观察帧；
- Runner 控制台：状态、账号启停、开始观察、暂停、恢复、急停、安全恢复、
  事件、动作记录、截图。

当前导入的 OAS 页面：

```text
page_login
page_main
page_guild
page_reward（OAS any_of 11 个变体）
page_mail（手工保留）
page_daily
page_network_error（OAS 网络异常/断线）
...以及 OAS default_pages.py 中其余 global 页面，共 47 个页面定义
```

### Phase 2：单步人工动作

已实现但默认关闭：

- 仅允许 `observe` / `assist` 模式；
- `assist` 需要 `RUNNER_ACTIONS_ENABLED=1`；
- 动作只来自 `gateway/runner/assets/actions.json`；
- 提议动作时重新截图、识别页面、模板定位目标；
- 先写 `runner_approvals`，**不直接执行**；
- 人工通过 API/UI 批准后，Runner 再检查页面和目标是否未变化；
- 在 OAS 模板矩形内取中心加少量像素抖动，不点击矩形外；
- 点击后按 `expect.page` 验证，超时未到达预期页面则
  `PAUSED_SAFETY`；
- 审批有 TTL；过期自动失效并安全暂停；
- 每次动作写 `runner_actions` 审计，包含页面前后、结果、耗时、
  截图路径。

当前配置的低风险动作：

```text
main_goto_daily  page_main -> page_daily
daily_back       page_daily -> page_main
```

这些按钮和 ROI 直接来自 OAS：

```text
I_MAIN_GOTO_DAILY
I_UI_BACK_YELLOW
```

### 限额与配额

动作请求和执行会经过 `runner_usage` 检查，任一限制触发时：

```text
不生成/不执行动作
写事件
账号进入 PAUSED_SAFETY
需要人工安全恢复
```

默认值：

```text
每分钟动作数           8
最小动作间隔           0.8s
同目标冷却             8s
会话最长时长           50m
每日活跃最长时长       120m
每日动作数上限         120
单会话动作数上限       30
```

`usage` 会随账号详情 API 返回，UI 展示今日动作、会话动作、每分钟计数和活跃时长。

### P0 控制与动作安全加固（2026-12-24）

- 急停在一个事务内：
  - 设置 `emergency_stop=1`；
  - 将 `pending/approved` 审批改为 `expired`；
  - 取消 `requested` 请求；
  - 将等待审批的账号改为 `PAUSED_SAFETY`；
- 审批决定/过期/claim 使用单事务和条件更新，重复批准不会第二次执行；
- Runner 重启后 `executing` 审批改为 `failed`、`processing` 请求取消，
  对应账号进入 `PAUSED_SAFETY`，不恢复旧动作；
- 动作配额在 `BEGIN IMMEDIATE` 事务内检查并扣减，并发审批最多消费一个配额；
- 同一 serial 的设备 Actor 共享；重复 serial 账号在 API 和 Runner 层均被拒绝/安全暂停；
- 暂停/禁用/账号启动会取消旧待审批和待处理请求。

### P1 Run/Trace、留存与备份（2026-12-24）

- 新增 `runner_runs` 和 `runner_run_steps`；
- 账号 start/enable/resume/safety-resume 生成新 run；
- pause/disable/safety-pause/急停结束当前 run；
- 动作提议写入 step，执行/验证/拒绝/过期/阻塞更新 step 结果、
  前后页面、耗时和截图路径；
- Runner 重启后把 `running` run 标记 `aborted`；
- 新增 API：

```text
GET /api/runner/runs
GET /api/runner/runs/{run_id}
GET /api/runner/runs/{run_id}/trace
GET /api/runner/accounts/{aid}/runs
GET /api/runner/accounts/{aid}/trace
```

- 新增 `runner/retention.py`：

```text
截图保留 7 天          RUNNER_SHOT_RETENTION_DAYS
事件保留 30 天         RUNNER_EVENT_RETENTION_DAYS
动作/审批保留 30 天    RUNNER_ACTION_RETENTION_DAYS
Run/步骤保留 30 天     RUNNER_RUN_RETENTION_DAYS
清理间隔 3600s         RUNNER_RETENTION_INTERVAL_S
```

  Runner 进程启动后会周期清理；先删截图，再删数据库记录；被近期动作
  引用的截图不会删。

- 新增 `runner/backup.py`：SQLite 在线备份 + integrity_check + 保留最近 N 份：

```bash
python -m runner.backup --db /data/cockpit.db --out-dir /data/backups --keep 7
```

### P0 验证重试策略（2026-12-24）

- 默认 `RUNNER_VERIFY_RETRY_MAX=0`（零重试）；
- 可配置为 `1`，语义仅是**延长一次验证窗口**，不会重复 tap/swipe/back，
  也不会绕过审批或配额；
- 遇到 blocking / unknown 页面、急停或 process 关闭时不重试；
- 重试写 `runner.action.verify_retry` 事件；仍然默认零重试。

### P1 OAS transition 候选、swipe 与异常页面（2026-12-24）

- `runner.import_oas` 额外解析 `page.connect(...)` 边，生成
  `assets/actions_candidates.json`（当前 77 条候选）；
- 候选动作只用于人工 review，不自动进入 `actions.json`；
- 新增 `kind=swipe` 动作：
  - 起止点必须位于配置安全矩形内；
  - 时长限制 100–3000ms；
  - 仍需人工审批、配额和页面验证；
- 页面规则支持 `blocking`，并识别 `page_warning*`、
  `page_verification*`、`page_captcha*`、`page_limit*` 前缀；
- assist 遇到未知页面、任何模式遇到 blocking 页面、动作提议遇到
  未知/blocking 页面时进入 `PAUSED_SAFETY` 并写事件；
- 增加 swipe、未知页面和 blocking 页面测试。

### P1 Playbook 状态机（2026-12-24）

- 新增 `runner/playbook.py` 与 `assets/playbooks.json`；
- Playbook 字段：

```text
id, mode, steps, max_steps, max_duration_s,
max_retries=0, require_approval=true, abort_on_unknown=true
```

- 校验强制 `require_approval=true`、`abort_on_unknown=true`、
  自动重试=0；不符合直接拒绝加载；
- 每个 step 只允许一个 allowlist action；
- 当前示例 playbook：

```text
daily_roundtrip:
  page_main main_goto_daily -> page_daily
  page_daily daily_back -> page_main
```

- Runner 状态机：

```text
每步重新截图/识别
  -> 未知/blocking 页面 -> PAUSED_SAFETY
  -> 生成 approval（不直接点击）
  -> 人工批准 -> claim -> 执行 -> 页面验证
  -> 下一步
  -> 全部完成 -> run completed / playbook done
```

- 任一步失败/拒绝/过期、超过 `max_duration_s`、动作不存在/当前页面不可用
  都会安全暂停并停止 Playbook；
- Playbook 状态持久化 `runner_playbook_state`；
- 服务重启后活跃 Playbook 标记 paused，相关账号进入 `PAUSED_SAFETY`；
- 新增 API：

```text
GET  /api/runner/playbooks
GET  /api/runner/accounts/{aid}/playbook
POST /api/runner/accounts/{aid}/playbook/start
POST /api/runner/accounts/{aid}/playbook/stop
```

Playbook 启动仍要求：

```text
RUNNER_ACTIONS_ENABLED=1
账号 enabled
mode=assist
无待审批/请求/其他 Playbook
所有 step 动作已在 actions.json review 通过
```

### P2 UI、实时刷新与异常入口（2026-12-24）

- Runner 控制台拆分为：

```text
控制
运行记录
Playbook
```

- 审批队列增加：
  - 剩余时间倒计时；
  - 动作/页面/坐标/预期页面/风险展示；
  - 审批前截图；
  - 普通动作 confirm 二次确认；
  - 非 low 风险输入动作 id 二次确认；
  - 拒绝原因输入；
  - 审批历史可从 Run trace 查看。
- Run 页面：
  - 账号运行记录列表；
  - trace 详情、步骤时间线、前后截图；
  - 动作/审批记录；
  - trace JSON 下载；
  - 新增步骤截图接口：

```text
GET /api/runner/runs/{run_id}/steps/{step_pk}/screenshot?which=before|after
```

- Playbook 页面：
  - 查看定义和步骤；
  - 启动/停止；
  - 当前 step/状态显示；
  - 只有 assist、已启用、无待审批、动作已 allowlist 才可启动。
- 账号详情页增加 Runner 入口并自动选中当前账号；
- Runner 事件使用 `/api/runner/stream` SSE 心跳触发刷新，2.5s 轮询继续作为断线兜底。

### P2 安全隔离（2026-12-24）

- 可选 Runner Token：

```text
OAS_RUNNER_TOKEN 或 OAS_API_TOKEN
X-API-Token / Authorization: Bearer
GET 图片/下载链接支持 ?token=
```

- CORS 不再默认允许 `*`，改为 `OAS_ALLOWED_ORIGINS` 白名单；
  同源 UI 不需要配置；
- `OAS_ENABLED=0` 时：
  - `/api/accounts`、`/api/oas`、`/api/service`、`/api/scheduler`、
    `/api/ai` 的写请求返回 503 `OAS_DISABLED`；
  - `/api/env` 和 WebSocket 能力隐藏旧 OAS 的
    process/config_write/accounts_create/config_hotload/screenshot 能力；
- 注意：这是 Runner API Token + 旧 OAS 入口隔离，不是完整登录系统；
  正式暴露 Gateway 仍建议反向代理鉴权或访问控制。

### P3 健康检查、校验与运维（2026-12-24）

- 新增 `/api/runner/health`（runner service heartbeat/process/actions 状态，
  Runner 离线返回 503）；
- Compose healthcheck 同时检查 gateway 和 Runner 健康（Runner 启用时）；
- 新增离线校验：

```bash
python -m runner.validate --asset-root /path/assets --oas-root /path/OAS
```

  校验 pages/actions/playbooks schema、缺失模板、ROI/阈值、未 allowlist
  的 Playbook 动作、重复 serial 警告；
- 新增运维手册 [13-operations-runbook.md](./13-operations-runbook.md)：
  启动/停止、急停、安全恢复、备份恢复、留存、鉴权、升级回退。

## 默认安全开关

```text
OAS_ENABLED=0
RUNNER_ENABLED=1
RUNNER_ACTIONS_ENABLED=0
process_enabled=0
账号 enabled=0
```

启用 assist 需要同时满足：

```text
RUNNER_ACTIONS_ENABLED=1
process_enabled=1
账号 enabled=1
账号 mode=assist
动作经过人工批准
```

任何一步不满足都不会执行 tap。

## 接口

控制：

```text
GET  /api/runner/status
POST /api/runner/process
POST /api/runner/emergency-stop
POST /api/runner/emergency-resume
```

账号：

```text
GET  /api/runner/accounts
GET  /api/runner/accounts/{aid}
POST /api/runner/accounts/{aid}/enable
POST /api/runner/accounts/{aid}/disable
POST /api/runner/accounts/{aid}/mode
POST /api/runner/accounts/{aid}/start
POST /api/runner/accounts/{aid}/pause
POST /api/runner/accounts/{aid}/resume
POST /api/runner/accounts/{aid}/safety-resume
GET  /api/runner/accounts/{aid}/events
GET  /api/runner/accounts/{aid}/actions
GET  /api/runner/accounts/{aid}/screenshot
```

单步人工动作：

```text
GET  /api/runner/actions
POST /api/runner/accounts/{aid}/actions/request
GET  /api/runner/accounts/{aid}/approvals
POST /api/runner/accounts/{aid}/approvals/{approval_id}
```

## 尚未完成

- 尚未在真机执行过动作；只做了模拟设备和单元测试；
- Playbook 目前只有示例 `daily_roundtrip`；`claim_mail`/
  `collect_rewards` 仍需先 allowlist 对应动作；
- 没有 trace 页面 UI（API 已提供）；
- 没有 OCR/VLM 辅助识别；
- 没有验证/CAPTCHA/处罚页面的真实截图/模板（已具备 blocking 框架）；
- 没有定时自动冷却和跨天调度；
- 没有视频/连续帧回放；
- 没有动作执行前的人工确认二次口令；
- 没有控制接口鉴权/CSRF 保护；
- 没有自动重试失败动作；验证重试可选最多一次，且不重复设备输入。

在启用 `RUNNER_ACTIONS_ENABLED=1` 前，应先完成真机 observe 验证和
至少一轮人工单步动作演练。
