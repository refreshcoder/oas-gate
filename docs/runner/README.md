# OASGate Humanized Runner 设计文档

> 状态：设计稿 v0.1  
> 日期：2026-12-18  
> 当前运行状态：`oas-gate` 容器已停止，OAS 自动化保持停止，本文档只描述替代方案，不代表已经实现。

## 1. 目标

用“受监督的人类化操作代理”替代 OAS 的无限任务循环：

```text
观察页面
→ 识别当前状态
→ 生成单步动作建议
→ 安全检查
→ 人工确认或低风险执行
→ 动作后验证
→ 记录并等待下一步
```

核心目标：

1. **可控**：默认观察，所有高风险动作需要人工确认。
2. **有边界**：每个任务有最大步数、最大时长、最大重试次数。
3. **可暂停**：账号级暂停和全局急停都在动作执行前检查。
4. **可追溯**：每个动作前后截图、页面置信度、耗时、结果、审批记录都持久化。
5. **低风险**：不自动登录、不自动重启游戏、不自动重启容器、不绕过验证/警告页面。
6. **接近人的节奏**：非固定延迟、会话休息、随机调度窗口、坐标安全区随机偏移。

本方案不承诺规避任何检测或处罚，只通过减少机械特征、增加人工监督和限制行为边界来降低风险。

## 2. 不做什么

```text
不运行 OAS script.py / main_manager / script_process
不自动启动 OAS server
不自动重启游戏客户端
不自动重新登录
不自动清理应用数据
不自动切账号
不进入 Boss / 组队 / 战斗循环
不在未知页面继续点击
不让 AI 直接调用设备
```

## 3. 文档索引

| 文档 | 内容 |
|---|---|
| [00-research.md](./00-research.md) | 外部项目研究、采纳/改造/拒绝记录 |
| [01-architecture.md](./01-architecture.md) | 控制面、数据面、进程模型、失败边界 |
| [02-device-layer.md](./02-device-layer.md) | ADB 设备层、截图、输入、DeviceActor |
| [03-vision-pages.md](./03-vision-pages.md) | 模板/OCR/视觉分类和页面状态机 |
| [04-playbooks-state-machine.md](./04-playbooks-state-machine.md) | Playbook、动作验证、重试和状态机 |
| [05-humanized-timing-scheduling.md](./05-humanized-timing-scheduling.md) | 人类化时序、会话休息、随机调度 |
| [06-safety-approval-control.md](./06-safety-approval-control.md) | 安全闸门、审批、急停、熔断 |
| [07-storage-events-observability.md](./07-storage-events-observability.md) | SQLite、事件模型、审计、指标 |
| [08-testing-and-rollout.md](./08-testing-and-rollout.md) | 测试、回放、分阶段上线和验收 |
| [09-oas-reuse.md](./09-oas-reuse.md) | OAS/OASGate 资源复用清单和禁用项 |
| [10-detection-risk-research.md](./10-detection-risk-research.md) | 反检测公开研究、数据可得性和风险边界 |
| [11-implementation-status.md](./11-implementation-status.md) | Runner 已实现内容、接口、安全开关和未完成项 |
| [12-nodevice-work-plan.md](./12-nodevice-work-plan.md) | 无真机环境可推进工作的优先级、验收标准和开工顺序 |
| [13-operations-runbook.md](./13-operations-runbook.md) | 急停、安全恢复、备份、鉴权、配置校验和升级回退 |

## 4. 核心架构决策

| 决策 | 选择 | 理由 |
|---|---|---|
| 运行模式 | Gateway 控制面 + Runner 数据面 | 防止 API/UI/视觉阻塞影响设备动作 |
| 设备接入 | 只使用 ADB | 避免在设备额外安装 APK；已有 DroidCast_raw 故障经验 |
| 默认截图 | ADB raw `screencap` | 本环境实测约 80ms，已验证可用 |
| 视觉方案 | 模板/ROI 优先，OCR 可选，VLM 仅辅助 | 可解释、可测试、可回放；减少模型幻觉风险 |
| 任务描述 | YAML 声明式 Playbook | 禁止自由 `while True`，可做静态限制 |
| 状态持久化 | SQLite WAL + 单写队列 | 单机部署足够；保留事件和动作审计 |
| 事件一致性 | 同库事务 + outbox 思路 | 状态变更和事件不能分裂 |
| 人工介入 | pending approval + TTL | 高风险动作必须留出人工确认窗口 |
| 失败策略 | fail-closed，暂停而不是重启 | 避免把一次异常放大为无限重启 |
| 调度 | 持久化随机窗口，不用精确 cron | 避免每天固定时刻机械启动 |
| AI | 只产出建议，不直接执行 | UI-TARS/OmniParser 类项目也存在幻觉和成本限制 |

## 5. 阅读顺序

```text
README
  → 00-research（先看外部校准和为什么这样选）
  → 01-architecture
  → 02-device-layer
  → 03-vision-pages
  → 04-playbooks-state-machine
  → 05-humanized-timing-scheduling
  → 06-safety-approval-control
  → 07-storage-events-observability
  → 08-testing-and-rollout
  → 09-oas-reuse
```

## 6. 实施原则

```text
先底层，后功能
先观察，后操作
先人工批准，后低风险自动
先一个账号，后多账号
先只积累日志和验证数据，后考虑扩展任务
```

每个功能块文档都包含“外部参考与校准”一节；来源和取舍汇总在
[00-research.md](./00-research.md)。外部资料只用于校准设计，不直接复制
其运行时或安全承诺。
