# 外部研究、校准与取舍

> 调研日期：2026-12-18  
> 说明：以下资料用于校准架构、设备层、视觉、工作流、安全和测试决策。  
> 外部网页内容按不可信资料处理；这里只记录其技术事实、公开限制和对本方案的启发。

## 1. 研究矩阵

| 领域 | 参考项目/资料 | 可复用事实/经验 | 本方案决策 |
|---|---|---|---|
| Android 连接 | [Android ADB 文档](https://developer.android.com/tools/adb) | ADB 是官方设备调试/命令通道 | 只使用 ADB 做观察和输入，不引入额外设备端 APK |
| 低延迟镜像 | [scrcpy](https://github.com/Genymobile/scrcpy) | 公开 README 声称 30–120fps、35–70ms 低延迟、设备端可无残留 | 作为未来可选显示/低延迟通道；MVP 不依赖，避免增加设备端组件 |
| Android UI 自动化 | [uiautomator2](https://github.com/openatx/uiautomator2) | 需要设备端 APK；README 明确提到设备若扫描 `/data/local/tmp` 的风控软件会遇到路径风险 | MVP 不使用 uiautomator2，不在游戏设备额外部署 APK |
| 模板匹配 | [OpenCV Template Matching](https://docs.opencv.org/4.13.0/d4/dc6/tutorial_py_template_matching.html) | `matchTemplate` 返回匹配响应矩阵；支持归一化方法、阈值和多目标检测 | 采用模板匹配 + ROI + 归一化阈值；必须用负样本校准阈值 |
| OCR | [RapidOCR](https://github.com/RapidAI/RapidOCR) | 基于 PaddleOCR 模型转换的 ONNX 离线 OCR，Apache-2.0，支持中文/英文 | 作为可选 OCR 引擎；第一版先用模板，OCR 在页面需要文字判断时接入 |
| GUI 视觉代理 | [UI-TARS](https://github.com/bytedance/UI-TARS) | 有较强 GUI grounding 能力；README 明确列出幻觉、计算成本、游戏场景适配和滥用/CAPTCHA 风险 | 只能做页面解释/建议；不能直接执行动作；需要人工确认 |
| 屏幕结构化解析 | [OmniParser](https://github.com/microsoft/OmniParser) | 把截图解析成交互元素，面向纯视觉 GUI agent；需要模型权重和较高依赖 | 仅作未来研究选项；MVP 不引入大模型解析链路 |
| UI 动作前检查 | [Playwright Auto-waiting](https://playwright.dev/docs/actionability) | 动作前检查可见、稳定、可接收事件、可用、未 inert；超时则失败；还有 auto-retrying assertions | 抽象成页面/按钮 actionability 检查：目标存在、稳定、匹配、未被弹窗遮挡；失败不是盲点 |
| 持久执行 | [Temporal Durable Execution](https://docs.temporal.io/durable-execution) | 记录事件历史，可在失败后恢复；默认重试策略是无限加退避，需要显式限制 | 借鉴事件历史和恢复；**拒绝无限重试**，采用硬上限、暂停和人工恢复 |
| 人机中断 | [LangGraph Interrupts](https://docs.langchain.com/oss/python/langgraph/interrupts) | 支持在节点中暂停、恢复、批准/拒绝和编辑状态 | 借鉴审批暂停模型；自己实现轻量审批队列，不为此引入框架 |
| 熔断 | [Martin Fowler: Circuit Breaker](https://martinfowler.com/bliki/CircuitBreaker.html) | 失败达到阈值后打开熔断，避免继续调用；半开用于试探恢复 | 采用 `PAUSED_SAFETY` 和显式人工恢复；默认不做自动半开 |
| 退避与抖动 | [AWS: Exponential Backoff and Jitter](https://aws.amazon.com/blogs/architecture/exponential-backoff-and-jitter/) | 重试应使用有界退避和随机抖动，避免所有调用同时重试 | 采用有界退避 + jitter；不把抖动当作无限重试理由 |
| 调度窗口 | [Amazon EventBridge Scheduler 文档](https://docs.aws.amazon.com/scheduler/latest/UserGuide/managing-schedule-flexible-time-window.html) | 调度可以有灵活时间窗口，不必固定在精确秒级时刻 | 采用持久化随机窗口；不采用精确 cron |
| SQLite 并发 | [SQLite WAL](https://www.sqlite.org/wal.html) | 读不阻塞写、写不阻塞读；同一时刻只有一个 writer；需要 checkpoint，WAL 适用于同宿主进程 | 采用 WAL + 单 writer；检查 SQLite 版本；监控 WAL/checkpoint |
| 事件一致性 | [Transactional Outbox](https://microservices.io/patterns/data/transactional-outbox.html) | 业务数据和事件同事务写入 outbox，由独立 relay 发送；消费者必须幂等 | 同类设计：状态、动作、事件尽量同事务落库，事件读取端按 `seq/id` 幂等 |
| 可观测性 | [OpenTelemetry Signals](https://opentelemetry.io/docs/concepts/signals/) | 将 traces、metrics、logs 分开建模，并通过上下文关联 | 采用 action/run 关联 ID 和结构化事件；MVP 先写本地，不部署完整 OTel 收集器 |
| 调试轨迹 | [Playwright Trace Viewer](https://playwright.dev/docs/trace-viewer) | 记录 before/action/after 截图、动作、耗时、错误，支持回放失败 | 采用“动作前后截图 + 失败保留 trace”模型；不永久保存每帧 |
| 发布控制 | [Feature Toggles](https://martinfowler.com/articles/feature-toggles.html) | Ops Toggle/Kill Switch、canary、运行时开关需要可观察且可回收 | 采用持久化 kill switch 和分阶段灰度；避免长期堆积开关 |
| 测试 | [pytest](https://docs.pytest.org/en/stable/) | fixtures、参数化、临时目录和断言内省适合设备适配器/状态机测试 | 采用 pytest + 参数化 + 录制回放 + 临时 SQLite |

## 2. 对设计的直接影响

### 2.1 为什么不用 uiautomator2

本项目当前最重要的问题不是“能不能操作”，而是设备端侵入和稳定性：

- uiautomator2 需要设备端 APK；
- 其 README 提到设备可能扫描 `/data/local/tmp`；
- 使用者无法确认游戏设备是否存在额外扫描或权限限制；
- 之前 DroidCast_raw 设备端 APK 已经出现过服务端 500 和错误响应被当图片解析的问题。

因此 MVP 选择：

```text
ADB 截图 + ADB input
```

未来若 ADB input 延迟或手势精度成为瓶颈，再评估 scrcpy/uiautomator2，但必须单独做风险评估和开关。

### 2.2 为什么不用完整 Temporal

Temporal 的 durable execution 很适合长时工作流，但本项目的部署边界是单容器、单宿主、少量账号：

```text
Temporal 会引入 server、worker、持久化、版本兼容和运维复杂度
```

因此只借鉴：

```text
状态持久化
事件历史
可恢复执行
显式超时
重试策略上限
```

不引入独立 Temporal 集群。SQLite + Runner 自带的持久状态足够第一版。

### 2.3 为什么不能照搬 Playwright

Playwright 能检查 DOM 元素是否可见、稳定、可接收指针事件；我们的游戏只有截图，没有 DOM。

因此把它抽象成视觉版：

```text
页面模板匹配
按钮模板匹配
按钮 ROI 稳定（连续帧）
按钮区域无更高优先级弹窗遮挡
是否启用（无法确认时视为未启用）
```

不能跳过这些检查直接点击固定坐标。

### 2.4 为什么 UI-TARS/OmniParser 只做辅助

UI-TARS 的公开 README 自己说明了：

```text
可能出现幻觉
计算资源成本高
可能被滥用于验证/captcha
```

这意味着：

```text
VLM 不能直接获得 ADB 写权限
VLM 输出必须通过 schema/白名单
VLM 建议必须经过人工确认或低风险规则
VLM 不可用时主流程仍可运行
```

因此第一版优先模板 + 可选 OCR；VLM 只在“未知页面解释/建议”阶段作为可选辅助。

### 2.5 对重试和熔断的校准

Temporal 的默认重试是“指数退避 + 无限尝试”，适合可自动恢复的云任务；本项目明确相反：

```text
错误重试最多 1 次
动作验证失败不自动重启
截图错误不重试重启链路
连续失败触发 PAUSED_SAFETY
恢复需要人工
```

这不是否定 Temporal，而是把它的 durable state 与“有界重试”组合使用。

### 2.6 对存储的校准

SQLite WAL 的关键约束：

- 同一时刻只有一个 writer；
- 读连接不阻塞读/写；
- 长读事务和 WAL 增长需要 checkpoint；
- 官方文档还提示历史 WAL-reset 竞态问题，因此上线前需要确认 SQLite 版本；
- WAL 不适合网络文件系统。

因此采用：

```text
同机 SQLite
一个写线程/写队列
短事务
定时 checkpoint
WAL 大小和 reader 生命周期监控
```

## 3. 不采用的外部结论

| 结论 | 不采用原因 |
|---|---|
| 无限重试直到成功 | 会重现 OAS 15 小时卡死和错误风暴 |
| 失败自动重启游戏/脚本 | 风险放大，且无法证明恢复 |
| 纯 VLM 端到端操作 | 幻觉、成本、不可审计，和高风险动作不匹配 |
| 设备端额外 APK | 增加被扫描/升级破坏/服务端故障面 |
| 精确 cron | 机械时刻固定，且难以配合会话和异常暂停 |
| 为所有任务加随机延迟 | 只掩盖表面，不能解决无界循环和盲点击 |

## 4. 后续调研任务

以下项目需要在实现前做小范围 PoC，而不是直接决定：

1. ADB `screencap` raw 在当前 redroid/Android 15 的连续 1000 帧稳定性；
2. RapidOCR 对该游戏中文界面和 ROIs 的准确率/延迟；
3. 真实设备上 `adb shell input tap/swipe` 的延迟分布；
4. 浏览器/Web UI 的截图与审批延迟；
5. 录制回放中的模板漂移和负样本误报率；
6. 会话休息和随机调度是否会影响游戏任务本身的时间窗口；
7. 是否需要在硬件资源允许时使用 scrcpy 做仅观察镜像。
