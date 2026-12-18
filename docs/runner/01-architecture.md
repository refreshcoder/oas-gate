# 架构：控制面、数据面和故障边界

## 1. 目标架构

```text
浏览器 / OASGate UI
        │ HTTP + WebSocket
        ▼
Gateway 控制面
  ├─ 账号与配置
  ├─ 审批 API
  ├─ 控制开关
  ├─ 状态投影
  └─ 查询/事件流
        │
        │ SQLite WAL + 持久化控制状态
        ▼
Runner 数据面（独立进程）
  ├─ AccountWorker(账号状态机)
  ├─ DeviceActor(serial 串行队列)
  ├─ VisionPool（模板/OCR 工作池）
  ├─ SafetyGuard
  ├─ Scheduler
  └─ AuditWriter
        │
        ▼
ADB Transport
        │
        ▼
redroid / Android
```

`OAS server` 不属于目标架构。目标模式默认 `OAS_SUPERVISED=0`，OAS 源码和配置可保留，但
不会启动 OAS 的脚本进程。

## 2. 控制面和数据面的职责

### Gateway 控制面

负责：

```text
浏览器 API
WebSocket 推送
账号配置读取
审批队列查询与决策
暂停/恢复/急停
状态投影和分页查询
审计与截图读取
```

不负责：

```text
直接调用 ADB
执行游戏动作
OCR/模板匹配
自动重启 OAS
自动修复游戏
```

### Runner 数据面

负责：

```text
每个账号一个 AccountWorker
每个 serial 一个 DeviceActor
截图、动作、等待、页面验证
安全检查和审批等待
调度和会话休息
动作审计
```

Runner 不直接向浏览器暴露 HTTP；通过 SQLite/控制接口和 Gateway 交换状态。

## 3. 进程模型

第一版采用：

```text
一个 Gateway 进程
一个 Runner 进程
一个 VisionPool（线程或进程池，按 OCR 负载决定）
每个 serial 一个 DeviceActor（Runner 内部的串行队列）
```

选择理由：

- 比“每个账号一个进程”更轻，先支持四个以内账号；
- 比“全部塞进 gateway 一个事件循环”更安全，OCR/截图不会阻塞控制面；
- DeviceActor 保证同一设备不会出现并发点击；
- 每个 AccountWorker 在 Runner 内独立捕获异常并暂停自己，进程级崩溃才触发全局暂停。

后续如果账号数量或隔离要求上升，再考虑每个账号一个子进程；不提前引入复杂度。

## 4. 进程通信

### 控制命令

Gateway 通过 SQLite 控制表或内部 IPC 写入命令：

```text
runner_control: process_enabled / emergency_stop / stop_reason
runner_accounts: enabled / mode / requested_action
runner_approvals: pending / approved / rejected / expired
```

Runner 在每次状态转换和动作前读取最新控制状态。

### 状态和事件

- 状态变化写入 `runner_*` 表；
- 事件写入统一事件表/outbox；
- UI 读取投影，WebSocket 推送增量事件；
- 不在内存里把 `ACCOUNTS` 字典作为唯一真相。

外部研究中的 durable execution 和 outbox 模式只借用思想：

- 状态和事件同事务持久化；
- 事件有唯一 `id/seq`；
- 消费/投影幂等；
- 进程重启后能恢复最后安全状态。

## 5. 失败边界和恢复

### Gateway 崩溃/重启

```text
Runner 发现控制租约丢失（建议 15s）
→ 不再执行新动作
→ 当前账号进入 PAUSED_SAFETY
→ 等 Gateway 恢复后由人工确认
```

第一版采用“控制面不可用时暂停”的 fail-closed 策略，而不是继续无人监督地运行。

### Runner 崩溃

```text
Runner 下次启动
→ 所有账号默认 PAUSED_SAFETY/IDLE
→ 不自动恢复上次任务
→ 读取持久化状态给出最后现场
```

### 账号 Worker 异常

```text
捕获 AccountWorker 异常
→ 只暂停该账号
→ 保存当前页面和最后动作
→ 其他账号继续/等待
```

### DeviceActor 异常

```text
ADB 超时/离线/截图损坏
→ 当前账号暂停
→ 不影响其他 serial
→ 不重启游戏、不重启容器
```

### 视觉 Pool 异常

```text
OCR/模板超时
→ 当前步骤失败
→ 不阻塞设备动作队列
→ 不产生任何点击
```

## 6. 启动和关闭

### 启动

```text
1. Gateway 读取配置和账号
2. Runner 读取 runner_control
3. 所有账号初始状态为 DISABLED 或 PAUSED_SAFETY
4. 仅人工显式开始后才允许观察/动作
5. OAS_SUPERVISED=0：不启动 OAS server
```

### 停止

```text
1. 写入 emergency_stop
2. AccountWorker 在下一个动作前停止
3. 等待当前 ADB 命令超时/返回
4. DeviceActor 队列清空
5. 不执行任何强杀游戏或模拟器动作
```

## 7. 部署模式

目标 Compose 配置增加明确模式：

```yaml
environment:
  OAS_SUPERVISED: "0"
  OAS_ENABLED: "0"
  RUNNER_ENABLED: "1"
```

`entrypoint.sh` 应尊重显式环境变量，不再强制：

```bash
export OAS_SUPERVISED=1
```

在迁移期可以保留旧 OAS 容器目录和配置只读挂载，但不再挂载 OAS server 的自动启动逻辑。

## 8. 为什么不直接采用大型框架

### 不采用完整 Temporal

Temporal 的事件历史和持久执行值得参考，但当前是单容器、单主机、少量账号，完整引入会带来
额外服务、数据库、worker 和运维复杂度。我们借用心智模型，不引入完整依赖。

### 不采用完整 LangGraph

LangGraph 的 interrupt/审批模型可以作为设计参考；审批本质上是“任务状态 + 待处理动作”的
领域逻辑，不需要为四个账号引入图执行框架。

### 不采用“浏览器自动化式”的隐式等待

Playwright 的自动等待建立在可查询 DOM 上。游戏只有截图，不能把 `wait` 变成无限等待；
必须有明确超时、重试上限和暂停出口。

## 9. 外部参考与校准

- [Temporal Durable Execution](https://docs.temporal.io/durable-execution)：借鉴事件历史、
  状态恢复和显式超时；不采用其默认无限重试。
- [Transactional Outbox](https://microservices.io/patterns/data/transactional-outbox.html)：
  状态与事件一致性；消费端需要幂等。
- [SQLite WAL](https://www.sqlite.org/wal.html)：同机单写、读写并发、checkpoint 和 WAL 增长
  约束。
- [LangGraph Interrupts](https://docs.langchain.com/oss/python/langgraph/interrupts)：
  人工暂停/恢复语义。
- [OpenTelemetry Signals](https://opentelemetry.io/docs/concepts/signals/)：
  trace、metric、log 的分离和关联思路。
- [Feature Toggles](https://martinfowler.com/articles/feature-toggles.html)：
  开关、kill switch、canary 与开关生命周期。

## 10. 验收点

```text
Gateway 重启时 Runner 不会自动恢复执行
Runner 崩溃后账号进入 PAUSED_SAFETY
单个 serial 的 ADB 命令严格串行
账号 A 的异常不影响账号 B
所有动作前都能看到最新安全开关状态
不存在 OAS 子进程自动拉起
```
