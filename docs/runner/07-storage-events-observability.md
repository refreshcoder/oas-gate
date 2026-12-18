# 存储、事件和可观测性

## 1. 存储目标

```text
状态可恢复
动作可回放
事件不丢
写入不拖垮设备循环
历史数据可清理
不要把每次截图 base64 塞进 DB
```

## 2. SQLite 模式

参考 [SQLite WAL](https://www.sqlite.org/wal.html)：

```text
PRAGMA journal_mode=WAL
PRAGMA synchronous=NORMAL 或 FULL（上线前明确）
一个写线程/写队列
多个只读查询连接
短事务
定时 checkpoint
监控 WAL 文件和 reader 生命周期
```

约束：

```text
同一时刻只有一个 writer
不得使用网络文件系统承载 WAL
上线前确认 SQLite 版本，避免已知 WAL-reset 竞态
长读事务必须分页/超时，避免 checkpoint starvation
```

## 3. 表结构

### `runner_control`

```text
id
process_enabled
emergency_stop
stop_reason
updated_at
```

### `runner_accounts`

```text
acc PRIMARY KEY
enabled
mode                 observe | assist | semi | auto
runner_state
playbook_id
run_id
step_index
last_page
last_error
session_started_at
updated_at
```

### `runner_runs`

```text
id PRIMARY KEY
acc
playbook_id
mode
state
started_at
ended_at
steps
actions
last_page
last_error
```

### `runner_actions`

```text
id PRIMARY KEY
run_id
acc
ts
step_id
kind                 tap | swipe | back | wait
target
risk
approval_id
source               rule | human | ai
page_before
page_after
result               ok | failed | skipped | blocked
duration_ms
screenshot_before
screenshot_after
error
```

### `runner_approvals`

```text
id PRIMARY KEY
acc
run_id
step_id
proposal_json
page
confidence
risk
status               pending | approved | rejected | expired
reason
created_at
decided_at
expires_at
```

### `runner_schedule`

```text
id PRIMARY KEY
acc
playbook_id
window_start
window_end
enabled
last_run_at
```

## 4. 事件模型

事件使用追加写，状态是可投影的：

```text
runner.session.started
runner.session.ended
runner.page.changed
runner.action.proposed
runner.action.approved
runner.action.rejected
runner.action.executed
runner.action.verified
runner.action.failed
runner.safety_paused
runner.control.changed
```

每个事件包含：

```text
event_id
ts
acc
run_id
type
data
origin
```

不应把普通调试日志逐条写进事件库。原始日志按日轮转；动作、审批、页面变化和错误结构化
写入。旧 OAS 事件库保留历史，但新 Runner 使用新表和独立事件流。

## 5. 一致性和 outbox

参考 [Transactional Outbox](https://microservices.io/patterns/data/transactional-outbox.html)：

```text
一次状态变化 + 对应事件在同一 DB 事务中提交
事件读取端使用 event_id/seq 幂等
UI 投影失败可重放
不要求设备动作和 DB 事件形成分布式事务
```

注意边界：

```text
动作已经发出但 DB 进程崩溃 → 下次不能自动重复动作
必须先暂停并要求人工检查页面
```

## 6. 截图和 trace

参考 [Playwright Trace Viewer](https://playwright.dev/docs/trace-viewer) 的
before/action/after 快照思路：

```text
正常动作：记录 before/after 路径和元数据
失败动作：保留 before/after 截图、页面识别、审批、错误
每帧截图不长期保留
截图文件按账号/日期/run_id 分层
DB 只存相对路径
```

默认保留策略建议：

```text
动作截图：7 天
失败现场：30 天
结构化动作/run 记录：90 天或按需求
原始日志：7–30 天轮转
```

## 7. 可观测性

参考 [OpenTelemetry Signals](https://opentelemetry.io/docs/concepts/signals/) 把
logs、metrics、traces 分开：

### Metrics

```text
runner_up
account_state
session_duration_seconds
actions_total{result}
action_latency_ms
screenshot_latency_ms
frame_validation_failures_total
page_confidence
unknown_page_total
safety_paused_total
approval_pending_count
approval_latency_ms
task_timeout_total
sqlite_wal_bytes
sqlite_busy_count
```

### Logs

```text
结构化 JSON
带 acc/run_id/action_id
不记录密码、token、完整无关个人数据
```

### Traces

第一阶段只需本地 `run_id/action_id` 关联；不强制部署完整 OTel collector。未来如果多进程
和远程诊断增加，再接入 OpenTelemetry。

## 8. 查询和 UI

```text
动作列表按 run_id 分页
截图列表按需加载
审批 pending 优先
账号状态只读最新投影
时间轴/统计走物化投影或索引查询
不每次页面打开都全量扫描事件表
```

## 9. 外部参考与校准

- [SQLite WAL](https://www.sqlite.org/wal.html)：并发、单 writer、checkpoint 和 WAL 约束；
- [Transactional Outbox](https://microservices.io/patterns/data/transactional-outbox.html)：
  状态/事件一致性和幂等；
- [OpenTelemetry Signals](https://opentelemetry.io/docs/concepts/signals/)：
  metrics/logs/traces 分离；
- [Playwright Trace Viewer](https://playwright.dev/docs/trace-viewer)：
  动作前后快照和失败轨迹。

## 10. 验收点

```text
动作记录与截图能按 run 回放
状态变化与事件不出现“状态已变但无事件”
SQLite 写入不会阻塞页面读取
大量日志不会把事件库灌爆
审批、失败、急停事件可查询
WAL 大小有监控和 checkpoint
```
