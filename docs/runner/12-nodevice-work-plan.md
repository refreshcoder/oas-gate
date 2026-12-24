# 无真机可推进工作计划

> 更新：2026-12-23  
> 目标：在不能连接真实 Android 设备的前提下，把 Runner 的安全性、可审计性、
> 资产覆盖和 UI 补齐；所有改动都能用模拟设备/回放/单元测试验证。
>
> 约束：
> - 不依赖真机截图重新校准 OAS 资产；
> - 不启动 OAS server，不执行真实 tap/swipe/back；
> - `RUNNER_ACTIONS_ENABLED` 保持 `0`，所有账号默认 disabled；
> - 真机只用于最终 observe/单步动作验收，不能用模拟测试替代。

## 执行进展

```text
2026-12-24：P0 第 1 批完成
  - 急停事务化失效 pending/approved 审批与 requested 请求
  - 审批/请求原子 claim、原子决定/过期、Runner 重启失败关闭
  - 配额单事务检查+扣减
  - serial 共享 Actor + 重复 serial 账号安全暂停/API 拒绝
  - 对应并发/恢复/重复 serial 测试通过
下一步：P1 Run/Trace/留存/备份
```

```text
2026-12-24：P1 Run/Trace/留存/备份 已完成
  - runner_runs / runner_run_steps / run API / trace JSON 导出
  - 留存清理（截图先删、近期引用保护、定时循环）
  - SQLite 在线备份、完整性检查和保留份数
下一步：OAS transition 动作导入 + swipe + 异常页面框架，或 Playbook 状态机
```

```text
2026-12-24：OAS transition 候选 + swipe + 异常页面框架 已完成
  - 77 条 OAS transition 候选输出到 actions_candidates.json（不自动启用）
  - swipe 动作解析、安全矩形校验、MockDevice 执行测试
  - blocking 页面与 assist 未知页面 fail-closed 安全暂停
下一步：Playbook 状态机，或 UI Run/Trace/审批页面
```

```text
2026-12-24：Playbook 状态机（Phase 3 核心）已完成
  - playbook 定义/校验/强制人工审批
  - step 提议 -> 审批 -> 执行 -> 验证 -> 下一步
  - 超时/未知/拒绝/失败 -> 安全暂停
  - 运行状态持久化，服务重启不续跑
  - 示例 daily_roundtrip + Mock 流程测试
下一步：UI 审批/Run/Trace/账号页，或鉴权/CSRF/旧 OAS 隔离
```

```text
2026-12-24：P2 UI、P2 安全隔离、P3 运维完成
  - Runner 控制台三页签：控制 / 运行记录 / Playbook
  - 审批倒计时、二次确认、拒绝原因、审批前截图
  - Run trace 步骤时间线、前后截图、下载
  - Playbook 列表/启动/停止
  - 账号详情 Runner 入口
  - SSE + 轮询兜底
  - 可选 Runner Token；CORS 白名单；旧 OAS 写接口 503 + 能力隐藏
  - /api/runner/health、runner.validate、运维手册、Compose healthcheck
下一步：全量回归 + 构建镜像 + 真机验收门槛
```

## 无真机计划完成情况

```text
P0 控制/动作安全加固             完成
P0 验证重试策略（默认0，可选1）  完成（仅延长验证窗口，不重复输入）
P1 Run/Trace/留存/备份           完成
P1 OAS transition 候选/swipe     完成（候选 77 条，仅 review，不自动启用）
P1 Playbook 状态机               完成（示例 daily_roundtrip）
P2 Runner UI/审批/Run/Trace     完成
P2 可选 Runner Token/CORS/旧 OAS 隔离 完成（全局登录仍建议反向代理）
P2 API/并发/故障/恢复测试        完成（Mock/单元/API）
P3 健康检查/配置校验/运维手册     完成
```

未完成但属于评审/真机门槛：

```text
从 77 条候选中人工 allowlist 更多动作
claim_mail / collect_rewards 的实际 Playbook
warning/verification/captcha/处罚页面真实样本
真实 OAS 模板在当前游戏版本命中率
真实 ADB observe 和单步动作
真正的浏览器端 UI 自动化测试（当前构建和 API 测试通过）
```

## 0. 当前基线

已完成：

```text
Phase 0 控制面/数据面拆分
Phase 1 ADB raw 截图 + OAS 页面识别 + 观察模式 + 控制台
Phase 2 单步人工提议/审批/执行/验证
OAS any_of/priority 识别
OAS 页面/素材导入器（47 个页面定义）
单账号动作限额、会话/每日配额、同目标冷却
```

当前最关键但尚未验证的部分：

```text
没有真机 observe / 动作演练
没有完整 Run/Trace 生命周期
没有多步 Playbook
没有控制接口鉴权/CSRF
旧 OAS 控制入口仍未隔离
```

## 1. 优先级总览

| 优先级 | 工作包 | 无真机可验证 | 大致规模 | 依赖 |
|---|---|---|---|---|
| P0 | 控制与动作 fail-closed 加固 | 是 | S–M | 无 |
| P0 | 设备 serial 互斥与重复账号防护 | 是 | S | 无 |
| P1 | Run/Trace、留存清理与备份 | 是 | M | P0 |
| P1 | OAS 页面/动作导入与 swipe 扩展 | 是 | M | 无 |
| P1 | Playbook 引擎（先定义、默认禁用） | 是 | M–L | P0/P1 |
| P2 | Runner UI 审批/回放/账号集成 | 是 | M | P1 |
| P2 | Gateway 鉴权、Origin/CSRF、旧 OAS 隔离 | 是 | M | 无 |
| P2 | 故障注入、API、并发与 UI 测试 | 是 | M | P0–P1 |
| P3 | 部署/运维/配置校验和 runbook | 是 | S–M | P1/P2 |

## 2. P0：控制与动作安全加固

### 2.1 急停必须让已挂起的动作失效

当前问题：急停会阻止新动作，但 `pending/approved` 审批可能仍留在数据库中；
急停解除后不能允许旧审批复活执行。

工作：

```text
急停 API 在一个事务内：
  - 设置 emergency_stop=1
  - 所有 pending/approved 审批改为 expired/cancelled
  - 所有 requested 动作请求改为 cancelled
  - 所有等待审批的账号进入 PAUSED_SAFETY 或明确 IDLE
  - 写审计事件
解除急停后不恢复旧审批，必须重新提议
```

验收：

```text
急停期间不执行设备命令
解除急停后旧 approval 不存在可执行状态
MockDevice 断言 tap 调用次数为 0
```

### 2.2 审批/请求状态机原子化

工作：

```text
request_action、process_request、approve/reject、execute
用单事务/条件 UPDATE 保证只能发生一次
重复批准、并发批准、迟到批准都幂等失败
审批过期与执行竞争时，过期优先
账号被 pause/disable/emergency_stop 后不能再执行
```

验收：并发测试下最多一次 tap；动作记录最多一条 `ok`。

### 2.3 配额检查与扣减原子化

当前 `action_allowed` 和 `consume_action` 是分开的检查/写入。工作：

```text
执行前在单个 SQLite 事务内完成检查 + 扣减
超限结果返回统一错误码
所有限额触发都进入 PAUSED_SAFETY 并写原因
增加跨账号/重启后的限额测试
```

### 2.4 动作验证与重试策略

工作：

```text
默认零重试，可配置最多一次有限重试
仅在“验证页面暂未出现”且未超总超时时重试
设备错误、未知页面、目标消失不重试
每次重试都消耗配额并写审计
```

### 2.5 serial 互斥与重复账号

当前每个账号各自创建 `DeviceActor`；若两个账号配置了同一个 serial，可能出现
独立锁并发访问同一设备。

工作：

```text
按 serial 建一个 DeviceActor，而不是按账号建
启动/启用时检测重复 serial
重复配置时拒绝动作并写事件，默认不自动合并账号
补充并发截图/点击测试
```

## 3. P1：Run/Trace、留存和备份

### 3.1 runner_runs 生命周期

新增持久化：

```text
runner_runs:
  id, acc, mode, playbook_id, started_at, ended_at,
  status, step_count, action_count, stop_reason
runner_run_steps:
  run_id, step_index, action_id, page_before, page_after,
  approval_id, result, duration_ms, screenshots
```

工作：

```text
observe/assist 每次会话生成 run
动作、审批、失败和暂停都关联 run_id
服务重启不自动延续旧 run
提供 run 列表/详情 API
```

### 3.2 Trace 查看与导出

```text
GET /api/runner/runs
GET /api/runner/runs/{run_id}
GET /api/runner/accounts/{aid}/trace?run_id=...
导出本地 JSON/trace 目录
每步包含 propose/approve/execute/verify 事件和前后截图
```

### 3.3 留存与清理

```text
RUNNER_SHOT_RETENTION_DAYS
RUNNER_EVENT_RETENTION_DAYS
RUNNER_ACTION_RETENTION_DAYS
定时清理器，默认保守保留
清理时先删截图，再删记录；保留安全事件
```

### 3.4 备份与迁移

```text
SQLite 在线备份脚本（WAL 安全）
runner_* 表 schema 版本号
旧库迁移测试
部署前自动备份检查
```

## 4. P1：OAS 资产和动作覆盖

### 4.1 从 OAS 页面图自动生成低风险动作目录

当前只有两个手工动作：

```text
main_goto_daily
daily_back
```

工作：

```text
解析 default_pages.py 的 connect 边
提取 RuleImage 按钮、ROI、roi_back、threshold、目标页面
生成候选动作清单和候选 source
只把明确 allowlist 的候选写入 actions.json
每个动作标记风险、expect.page、是否需审批
不自动启用任何新动作
```

可优先候选（仍需人工 review）：

```text
page_main -> page_mail / page_daily / page_reward 等
page_daily / page_mail 的关闭、返回和领取按钮
```

### 4.2 swipe 支持

```text
支持 kind=swipe
从 OAS RuleSwipe/滑动区域导入安全矩形和起止点
起止点必须在安全矩形内
每次 swipe 仍需审批和配额
MockDevice 断言坐标合法
```

### 4.3 异常页面框架

现有：

```text
page_network_error
page_reward any_of 变体
```

工作：

```text
支持把 warning / verification / captcha / limit 页面作为独立页面类型
没有真实截图时只提供配置 slot 和 fail-closed 流程：
  识别到 -> PAUSED_SAFETY
  未知 -> PAUSED_SAFETY（assist 模式）
不要伪造模板或降低阈值来“猜页面”
```

如果 OAS 仓库没有对应模板，就保留为真机后采集项，不在无真机阶段硬编码。

## 5. P1：Playbook 引擎

设计目标：多步流程默认不可用，先完成状态机和模拟测试。

### 5.1 定义格式与校验

```text
playbook JSON（后续可加 YAML 依赖）
字段：id, mode, steps, max_steps, max_duration_s,
      max_retries, require_approval, abort_on_unknown
step：action_id, expect_page, risk, optional
schema 校验失败 -> 拒绝加载
```

### 5.2 状态机

```text
IDLE
 → CAPTURE
 → CLASSIFY
 → WAIT_APPROVAL（风险步骤）
 → PREPARE
 → EXECUTE
 → VERIFY
 → NEXT_STEP / DONE
任何异常 → PAUSED_SAFETY
```

硬限制：

```text
最大步数
最大总时长
最大重试次数
最大风险等级
未知页面立即暂停
审批过期立即失效
不自动重启、不自动恢复旧 run
```

### 5.3 先建的 Playbook

先只写定义和 Mock 测试，不启用：

```text
observe  （纯观察）
claim_mail（邮件领取）
collect_rewards（低风险奖励领取）
```

验收：

```text
MockDevice 执行 3 个场景：成功、未知页面、审批拒绝/超时
每次执行有 run、步骤、截图、事件
超限/失败不产生后续 tap
```

## 6. P2：Runner UI 完善

### 6.1 审批体验

```text
审批队列和倒计时
批准前展示目标截图、坐标、风险、预期页面
二次确认（风险高时必须输入确认词）
拒绝原因选择
审批历史/筛选
待审批数量角标和提示
```

### 6.2 Run/Trace 页面

```text
运行历史列表
单次 run 时间线
每步 before/after 截图
动作/审批/事件/错误并排
下载 trace JSON
```

### 6.3 账号页集成

```text
Runner 状态嵌入账号详情，而不是只藏在全局面板
拓扑：当前页面、Observing、PAUSED_SAFETY 原因
配额/活跃时间/下次可执行时间
明显标注 Phase 1/2 只支持 observe/assist
```

### 6.4 实时性

```text
方案：SSE 或 WebSocket 推送事件/状态
保留 2.5s 轮询作为断线兜底
心跳断开/服务离线明显提示
```

## 7. P2：安全隔离

### 7.1 控制接口保护

```text
增加登录/会话或本地 API token
写操作校验 Origin + CSRF token
限制 CORS 到可信来源，不能继续使用 *
所有 runner 控制 API 需要鉴权
审计谁在何时批准/暂停/急停
```

### 7.2 旧 OAS 路径隔离

当前 `OAS_ENABLED=0` 已跳过 OAS 启动循环，但旧 API/UI 仍存在。工作：

```text
OAS_ENABLED=0 时禁用旧 OAS 启停/重启/更新接口
隐藏或明确标注旧 OAS 控制 UI 不可用
前端不能通过旧入口绕过 Runner 直接启动任务
增加“OAS 已禁用”状态测试
```

### 7.3 配置安全

```text
配置文件不落明文密钥
运行目录权限收紧
截图目录访问审计
服务只监听可信网络或通过代理暴露
```

## 8. P2：测试与质量

### 8.1 无真机测试矩阵

| 类别 | 测试 |
|---|---|
| 单元 | any_of/priority/阈值边界、配额、TTL、状态转换 |
| 状态机 | 提议-批准-执行-验证-暂停全路径 |
| 并发 | 双批准、批准与过期竞争、急停与执行竞争 |
| 故障注入 | ADB 超时、截断、黑帧、错误文本、设备离线 |
| 回放 | OAS 模板合成图、页面变体、未知页面 |
| API | 权限、CSRF/Origin、404/409 错误、幂等 |
| UI | Runner 面板、审批、筛选、快捷键（可加浏览器测试） |
| 数据 | SQLite 迁移、备份恢复、清理、重启恢复 |

### 8.2 CI 验收

```text
scripts/test-all.sh gateway
web build
镜像构建
Runner 进程启动 smoke test
无动作默认状态断言
```

## 9. P3：部署和运维

```text
Docker healthcheck 区分 gateway/runner
失败时不自动启动 OAS 或自动点击
保留容器停止的默认运行说明
日志轮转/大小限制
Runner 配置校验（误配 serial、重复账号、无效资产）
运维 runbook：
  停止、急停、安全恢复、备份恢复、版本回退
保留 30 天事件和自定义截图保留期
```

## 10. 需要真机才能完成的门槛（不能替代）

以下事项不属于“无真机可完成”的验收范围：

```text
实际 1280x720 截图与 OAS 模板在当前游戏版本的命中率
warning / verification / captcha / 限制页面真实样本
真实 ADB 输入时序与触摸响应
tap/swipe/back 后页面是否真正跳转
claim_mail / collect_rewards 的完整流程
游戏是否出现风控提示或账号处罚
```

真机阶段顺序：

```text
1. 单账号 observe（不启用动作）
2. 核对页面识别、截图、事件、未知页面暂停
3. 单步 assist 人工动作
4. 观察失败/过期/急停行为
5. 再考虑低风险 Playbook，至少人工监督 3 天
```

## 11. 推荐开工顺序

```text
第 1 批：P0 急停失效旧审批 + 状态机原子化 + serial 互斥
第 2 批：测试补强（并发/故障注入/API 安全）
第 3 批：runner_runs + trace + 留存 + 备份
第 4 批：OAS transition 动作导入 + swipe + 异常页面框架
第 5 批：Playbook 状态机 + Mock 场景
第 6 批：UI 审批/trace/账号页 + SSE/WS
第 7 批：鉴权/CSRF/旧 OAS 隔离
第 8 批：镜像/部署/runbook + 回归
```

完成前 7 批并全量回归通过后，仍保持：

```text
RUNNER_ACTIONS_ENABLED=0
账号默认 DISABLED
没有真机验收不开启真实动作
```
