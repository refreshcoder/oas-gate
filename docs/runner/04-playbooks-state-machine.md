# Playbook、动作验证与状态机

## 1. 为什么是声明式 Playbook

旧 OAS 的任务本质是 Python 控制流：

```text
while 1:
    wait
    click
    if unknown: continue
    if boss: restart
```

这种结构很难证明“不会无限运行”。本方案把任务限制为有限状态机：

```text
只列出观察、动作、预期结果和边界
Runner 负责执行、验证、暂停和审计
```

## 2. 账号状态机

```text
DISABLED
  │ 用户启用
  ▼
IDLE
  │ 用户启动 Playbook
  ▼
OBSERVING
  │ 页面识别
  ├─ 未知/低置信度 → PAUSED_SAFETY
  ├─ 等待审批 → WAITING_APPROVAL
  ▼
EXECUTING
  ▼
VERIFYING
  ├─ 成功 → WAITING/NEXT_STEP/SESSION_BREAK/IDLE
  ├─ 一次失败 → 重试一次
  └─ 仍失败 → PAUSED_SAFETY
```

持久化状态字段：

```text
runner_state
playbook_id
run_id
step_index
last_page
last_action
last_error
session_started_at
pause_reason
```

## 3. 一次动作的生命周期

```text
1. 读取最新控制状态
2. 检查急停/账号暂停/会话限制
3. 截图并识别页面
4. 检查页面白名单和步骤前置条件
5. 检查目标按钮存在、稳定、安全
6. 生成 ActionProposal
7. 根据风险等级进入审批或直接允许
8. 等待随机动作延迟
9. 执行单个 ADB 动作
10. 随机等待后开始页面验证
11. 验证结果写入审计
12. 成功才允许下一步
```

第 1–8 步任何一步失败，都不执行设备动作。

## 4. Playbook 格式（草案）

```yaml
id: claim_mail
version: 1
risk: low
description: 打开邮件并领取奖励

start:
  page: page_main
  approval: required

limits:
  max_steps: 20
  max_actions: 12
  max_seconds: 360
  max_retries_per_step: 1
  max_actions_per_minute: 8

steps:
  - id: open_mail
    observe:
      page: page_main
      visible: [button_mail]
    act:
      type: tap
      target: button_mail
      risk: low
    expect:
      page: page_mail
      timeout_s: 10

  - id: read_all
    observe:
      page: page_mail
      visible: [button_read_all]
    act:
      type: tap
      target: button_read_all
      risk: low
    expect:
      any_page: [page_mail_detail, page_mail]
      timeout_s: 12

  - id: claim
    observe:
      page: page_mail_detail
      visible: [button_claim]
    act:
      type: tap
      target: button_claim
      risk: low
    expect:
      page: page_mail
      timeout_s: 12

on_unknown:
  action: pause

on_timeout:
  action: pause

on_verification_failed:
  action: pause
```

## 5. 静态校验规则

Playbook 加载时必须拒绝：

```text
没有 id/version
risk 不在 low/medium/high
没有 max_steps/max_seconds/max_retries_per_step
目标不在资产注册表
expect 页面不在页面白名单
出现自由循环
出现显式 shell
出现固定裸坐标 tap
出现自动 restart/login/force-stop
同一步骤无限重复
缺少 on_unknown/on_timeout
```

## 6. 重试语义

沿用有界策略，不采用 Temporal 默认的无界重试：

```text
瞬时视觉抖动：
  重试 1 次，随机退避 0.8–2.0s
页面验证失败：
  重试 1 次，等待 1.5–3.0s
仍失败：
  PAUSED_SAFETY
未知页面：
  不重试，直接暂停
设备离线：
  不重试，直接暂停
warning/verification：
  不重试，直接暂停
```

“重试”指当前步骤重试，不是重启游戏、不是重启脚本、不是重启容器。

## 7. 状态持久化和恢复

参考 [Temporal Durable Execution](https://docs.temporal.io/durable-execution) 的
状态恢复思想：

```text
当前 run_id、step_index、页面、动作、时间戳写入 DB
进程重启后先恢复“最后状态”
但从 PAUSED_SAFETY/WAITING_APPROVAL 开始
必须人工确认才继续
```

不自动从上次动作继续；否则可能在动作执行到一半时重复点击。

## 8. 验证规则

每个动作后验证：

```text
预期页面出现
预期按钮出现/消失
不出现 warning/verification/unknown
当前页面置信度达标
等待时间在 timeout_s 内
```

验证失败时：

```text
保存动作前截图、动作后截图、页面识别结果
记录失败原因
进入 PAUSED_SAFETY
```

## 9. 示例：observe 模式

```yaml
id: observe
version: 1
risk: low
description: 只观察，不执行任何动作
limits:
  max_steps: 1
  max_actions: 0
  max_seconds: 60
steps:
  - id: look
    observe:
      page: any
    act:
      type: none
```

这是第一版默认 Playbook；其他 Playbook 只有在观察数据验证后才允许启用。

说明：`observe` 是特殊只读模式，允许 `page: any` 做观察；但识别到任何页面都不会产生
动作，也不会绕过未知页面/验证页面的安全暂停规则。业务 Playbook 不允许使用 `page: any`
作为动作前置条件。

## 10. 外部参考与校准

- [Playwright Auto-waiting](https://playwright.dev/docs/actionability)：动作前检查、
  auto-retrying assertions 和超时失败；本项目把它抽象成视觉版 pre/action/expect。
- [Temporal Durable Execution](https://docs.temporal.io/durable-execution)：事件历史、
  持久状态和显式超时；拒绝其无界重试默认值。
- [Circuit Breaker](https://martinfowler.com/bliki/CircuitBreaker.html)：失败阈值后停止，
  避免继续调用放大故障。

## 11. 验收点

```text
一个 Playbook 完整执行有 step/action 上限
未知页面不会进入下一步
验证失败最多重试一次
进程重启不会重复执行未确认动作
任何 Playbook 都不能调用重启/登录能力
单任务超过最大时长一定暂停
```
