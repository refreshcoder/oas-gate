# 测试、回放与分阶段上线

## 1. 测试策略

参考 [pytest](https://docs.pytest.org/en/stable/) 的 fixtures、参数化和临时目录模式。

```text
单元测试：状态机、限制、计时、安全规则
适配器测试：ADB 输出解析、截图校验
回放测试：历史截图 → 页面分类/动作验证
故障注入：设备离线、截图截断、未知页面、超时、审批过期
真机测试：单账号、人工监督、先 observe
```

## 2. MockDevice

定义 `MockDevice`，用固定截图和脚本响应模拟：

```text
screenshot() → 预置 Frame
tap() → 验证坐标/动作白名单
swipe/back 同上
state() → 可切换 online/offline
```

测试可以断言：

```text
不会向未知页面发送动作
没有批准不会执行动作
动作超时后不继续下一步
设备离线时没有后续 tap
急停后的动作全部被拒绝
同一 serial 不会并发命令
```

## 3. 截图回放

使用真实截图建立金样本：

```text
runner/tests/fixtures/pages/
  page_main/*.png
  page_mail/*.png
  page_reward/*.png
  unknown/*.png
  warning/*.png
  verification/*.png
```

每个样本记录：

```text
期望 page
期望 unknown
允许/不允许的按钮
来源（OAS 历史错误截图/当前采集）
分辨率
```

测试需要覆盖：

```text
正常截图
暗色页面
动画帧
弹窗遮挡
截断/损坏数据
错误文本被当图片
分辨率变化
```

## 4. 故障注入矩阵

| 故障 | 期望行为 |
|---|---|
| ADB 离线 | 当前账号暂停，不重启 |
| 截图截断 | 重试一次，仍失败暂停 |
| 页面未知 | 立即暂停，保存现场 |
| 页面验证失败 | 一次重试后暂停 |
| 审批过期 | 拒绝，不执行 |
| 审批 pending | 不点击，保持等待 |
| 设备返回错误文本 | 画面校验失败，绝不解析成图片 |
| 动作超时 | 取消，记录，暂停 |
| Gateway 断连 | Runner 暂停新动作 |
| Runner 崩溃 | 重启后不自动恢复任务 |

## 5. 回放和 trace

参考 [Playwright Trace Viewer](https://playwright.dev/docs/trace-viewer)：

```text
每个失败 Run 保留：
  - 动作列表
  - 每步 before/after 截图
  - 页面分类结果
  - 审批记录
  - 错误
  - 耗时
```

第一版可以用本地 JSON + 文件目录，不要求引入浏览器 trace 工具。

## 6. 分阶段上线

### Phase 0：隔离和备份

```text
OAS 容器保持停止
OAS_SUPERVISED=0
OAS_ENABLED=0
备份当前 SQLite 和账号配置
新增 runner_* 表
所有账号 runner disabled
```

### Phase 1：只观察

```text
Gateway/Runner 分进程
ADB raw 截图
Frame 校验
页面模板识别
UI 实时预览
审计
不产生任何点击
```

验收：

```text
不产生动作
未知页面 100% unknown
Runner 崩溃后不自动恢复
```

### Phase 2：单步人工动作

```text
人工逐次批准
只允许 tap/back
动作前后截图
动作后验证
审批 TTL
```

验收：

```text
没有批准绝不点击
验证失败最多重试一次
急停可阻止新动作
```

### Phase 3：低风险 Playbook

只实现：

```text
observe
claim_mail
collect_rewards
```

单账号、assist 模式、人工监督运行 3 天。

验收：

```text
无未知页面循环
无自动重启
无任务超时失控
动作频率符合限制
人工能暂停/恢复
```

### Phase 4：有限半自动

```text
low 风险动作可自动
medium/high 仍需审批
随机调度窗口
会话休息
每日活跃上限
```

仍不放开：

```text
登录
重启游戏
Boss/组队/战斗
自动切账号
```

### Phase 5：AI 辅助（可选）

AI 只生成页面解释/动作建议/Playbook 草案；必须通过：

```text
schema
动作白名单
安全闸门
人工审批
```

## 7. 灰度与开关

参考 [Feature Toggles](https://martinfowler.com/articles/feature-toggles.html)：

```text
账号级开关：enabled
模式开关：observe/assist/semi/auto
动作组开关：low risk
Playbook 开关
全局 kill switch
```

Ops Toggle 必须：

```text
可在运行时切换
有明确说明
过期清理
在 UI 暴露当前状态
```

不要创建大量长期开关；每个开关都要有回收计划。

## 8. 测试验收标准

```text
未知页面自动暂停 100%
错误截图进入动作 0%
自动重启游戏 0
自动重启容器 0
自动登录 0
审批越权 0
单账号暂停影响其他账号 0
急停响应 < 1 秒（动作前检查）
同 serial 并发动作 0
动作可追溯 100%
```

## 9. 外部参考与校准

- [pytest](https://docs.pytest.org/en/stable/)：fixtures、参数化、临时数据库、断言内省；
- [Playwright Trace Viewer](https://playwright.dev/docs/trace-viewer)：失败轨迹和
  before/after 快照；
- [Feature Toggles](https://martinfowler.com/articles/feature-toggles.html)：canary、
  Ops Toggle、kill switch 和开关回收；
- [Temporal Durable Execution](https://docs.temporal.io/durable-execution)：持久状态和恢复
  对测试的要求，同时明确不采用无界重试。

## 10. 上线暂停条件

任一出现立即停止灰度并保留现场：

```text
未知页面被继续点击
连续任务运行超过硬上限
出现自动登录/重启路径
审批记录缺失
设备端出现额外 APK 或系统改动
游戏出现 warning/verification/限制
操作频率持续异常
审计无法解释某次动作
```
