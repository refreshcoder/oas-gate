# 安全闸门、审批与急停

## 1. 默认策略

```text
默认观察
默认不自动执行
所有高风险动作人工批准
未知页面立即暂停
失败不自动重启
```

安全闸门是执行前最后一道防线，优先于 Playbook、AI 和 UI 请求。

## 2. 动作风险等级

| 等级 | 动作示例 | 默认策略 |
|---|---|---|
| low | 打开邮件、领取奖励、返回主界面 | assist 模式可审批后执行；semi 可自动 |
| medium | 进入陌生页面、滚动列表、关闭非明确弹窗 | 必须人工确认 |
| high | 登录、重启游戏、切账号、组队、战斗、好友交互、消耗资源 | 第一版禁止自动，必须人工操作 |
| forbidden | 任意 shell、自动清理数据、修改系统设置、验证码绕过 | 代码层禁止 |

## 3. 动作执行前检查

```text
1. 全局 emergency_stop 是否为真
2. 账号 enabled 是否为真
3. 账号是否 PAUSED_SAFETY
4. 是否处于观察模式
5. 当前页面是否在白名单
6. 目标按钮是否在按钮白名单
7. 目标是否在安全 ROI
8. 页面/目标置信度是否达标
9. 是否满足频率/冷却/会话限制
10. 是否需要审批且已经获得批准
11. 命令是否在设备能力白名单
```

任一失败：

```text
不执行动作
记录安全检查失败
必要时进入 PAUSED_SAFETY
```

## 4. 审批队列

审批记录：

```text
approval_id
acc
run_id
step_id
page
confidence
proposed_action
risk
expires_at
status
```

状态：

```text
pending → approved
         → rejected
         → expired
```

默认 TTL 为 5 分钟；到期自动拒绝并暂停，不能用一个长期有效的批准执行任意后续动作。

审批展示：

```text
当前截图
目标按钮高亮框
页面名称与置信度
动作类型/目标/风险
为什么提出这个动作
批准一次 / 拒绝 / 暂停全部
```

参考 [LangGraph Interrupts](https://docs.langchain.com/oss/python/langgraph/interrupts) 的
“暂停-等待人工-恢复”语义；本方案使用简单审批表，不引入图执行框架。

## 5. 模式

### observe

```text
只截图、识别、记录
不产生动作
```

### assist

```text
产生动作建议
所有动作等待人工批准
```

### semi

```text
只有 low 风险动作可按策略执行
中高风险仍需批准
```

### auto

```text
默认禁用
需要在至少 3 天无异常观察后人工开启
仍受全部 SafetyGuard 限制
```

## 6. 暂停和急停

### 账号暂停

```text
只影响该账号
清空待执行动作
不删除运行记录
```

### 全局急停

```text
立即拒绝所有新动作
清空所有待执行动作
所有账号停止
必须人工解除
```

### 熔断

参考 [Martin Fowler: Circuit Breaker](https://martinfowler.com/bliki/CircuitBreaker.html)：

```text
连续失败达到阈值 → PAUSED_SAFETY
不再继续尝试
不使用自动半开
由人工检查截图、日志和设备后恢复
```

## 7. 必须立即停止的场景

```text
游戏出现 warning / verification / 封禁/限制提示
页面未知或置信度低
点击后页面无变化
连续 2 次动作验证失败
设备离线
截图损坏
动作频率异常
任务超时
OCR/VLM 输入异常
人工按急停
```

停止时保留：

```text
当前截图
最近动作记录
当前 Playbook/步骤
设备状态
停止原因
```

## 8. 不接受的能力

```text
绕过验证码/人脸/实名
自动登录
自动重启游戏
自动切账号
自动修改系统设置
任意 shell
让 AI 直接发 ADB 命令
通过审批后永久放行同一动作
```

UI-TARS 等 GUI agent 项目的公开文档也明确提示验证/CAPTCHA 滥用和模型幻觉风险；因此
验证页面只能触发人工接管，不能成为自动 Playbook 的一部分。

## 9. 外部参考与校准

- [LangGraph Interrupts](https://docs.langchain.com/oss/python/langgraph/interrupts)：
  人工批准、拒绝、状态暂停/恢复；
- [Circuit Breaker](https://martinfowler.com/bliki/CircuitBreaker.html)：失败阈值、熔断和
  不做自动重试放大；
- [Feature Toggles](https://martinfowler.com/articles/feature-toggles.html)：Ops Toggle、
  kill switch、canary；
- [UI-TARS](https://github.com/bytedance/UI-TARS)：验证/CAPTCHA 滥用和幻觉限制；
- [Playwright Auto-waiting](https://playwright.dev/docs/actionability)：检查失败应超时结束，
  而不是继续执行。

## 10. 验收点

```text
未知页面/验证页面立即暂停
审批过期后动作不能执行
急停后在 1 秒内阻止新动作
账号 A 暂停不影响账号 B
任何日志中都没有自动重启游戏命令
自动执行只发生在明确允许的 low 风险白名单
```
