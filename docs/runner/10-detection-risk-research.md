# 反检测相关知识、公开数据与风险边界

> 调研日期：2026-12-18  
> 结论先行：没有一个公开、通用、可保证有效的“反检测配方”；公开研究主要证明一件事——
> 游戏风控通常看**服务端行为、账号历史和游戏内产出**，而不是只看客户端输入间隔。  
> 本文只用于校准风险模型和产品边界，不提供绕过验证码、隐藏设备环境或对抗具体风控规则的操作。

## 1. 风控不是单一检测

至少分四层：

```text
设备/客户端完整性
输入与操作节奏
游戏内行为和经济产出
账号/多账号关联
```

本方案已经明确不能只靠“延迟随机化”解决。延迟只是其中一层，而且过度规则化本身也可能成为
新的统计特征。

## 2. 公开研究给出的结论

### 2.1 游戏公司已经有生产级行为检测

[NGUARD: A Game Bot Detection Framework for NetEase MMORPGs](https://doi.org/10.1145/3219819.3219925)
（KDD 2018）摘要描述了一个部署在 NetEase MMORPG 组合中的框架：

- 同时使用监督学习和无监督方法；
- 根据训练数据中观察到的行为模式检测已知 bot；
- 用无监督聚类发现新 bot；
- 强调对“mutated patterns”和账号设计的鲁棒性；
- 已实际部署于多个生产 MMORPG。

对本项目的意义：

- 网易于 2018 年就已经公开描述了结合监督/无监督的行为检测框架；
- 该论文没有说它针对 Onmyoji，也不代表具体规则，但说明“脚本行为”是成熟的业务风控对象；
- 单纯让动作间隔看起来随机，不足以证明安全；
- 检测可能使用服务端事件、账号历史、经济行为等我们看不到的数据。

### 2.2 重复性任务和经济行为是重要特征

[Multimodal game bot detection using user behavioral characteristics](https://doi.org/10.1186/s40064-016-2122-8)
（SpringerPlus 2016，开放获取）摘要指出：

- 观察到的 bot 行为特征是执行与金币 farming、交易相关的**重复性任务**；
- 论文使用某大型 MMORPG 公司提供的数据；
- 论文报告相对于封禁账号列表达到 96.06% 的检测准确率。

对本项目的意义：

- “重复、固定顺序、长时间持续产出”本身就是风险信号；
- 不应该把任务做成无限循环、全天不休息、固定顺序的高产出流水线；
- 会话限制、随机窗口、人工确认不只是体验问题，也是风险控制的一部分。

### 2.3 轨迹和输入行为也是研究对象

公开研究包括：

- [BeCAPTCHA-Mouse: Synthetic mouse trajectories and improved bot detection](https://doi.org/10.1016/j.patcog.2022.108643)
  （Pattern Recognition 2022）；
- [Learning Human Behavior for Bot Detection: A Perspective on Mouse Movement](https://doi.org/10.1109/cac59555.2023.10451138)
  （2023 China Automation Congress）；
- [Web Bot Detection Using Mouse Movement](https://doi.org/10.23919/jnic58574.2023.10205593)
  （JNIC 2023）。

这些工作说明输入轨迹/节奏是 bot detection 的特征空间之一，也说明合成轨迹和检测模型会持续
对抗。它们不是“通过检测”的保证，且多数不是 Android 触屏游戏数据。

### 2.4 设备完整性是另一条独立信号

[Android Play Integrity API](https://developer.android.com/google/play/integrity/overview) 提供
应用/设备完整性判断，服务端可据此决定是否信任运行环境。它和输入行为是不同层：

```text
行为看起来自然 ≠ 设备环境可信
设备环境正常 ≠ 账号行为正常
```

本项目的低侵入方案：

```text
不在设备安装额外 APK
不使用 uiautomator2 设备端服务
不使用隐藏/注入/绕过工具
不修改 Android 系统设置
设备可信性不满足时，停止而不是伪装
```

参考 [uiautomator2 README](https://github.com/openatx/uiautomator2) 中关于设备扫描
`/data/local/tmp` 风控软件的提示，以及之前 DroidCast_raw 设备端服务故障的实际经历。

### 2.5 人类时序的统计分布只说明变异性

人类反应/操作时间常呈偏态分布，公开讨论可见
[Log-normal Distributions across the Sciences](https://doi.org/10.1641/0006-3568(2001)051[0341:LNDATS]2.0.CO;2)
和 [Log-normal statistics in e-mail communication patterns](https://arxiv.org/abs/physics/0605027)。

这可以支持“不要用固定延迟”的设计，但不能推出：

```text
使用 log-normal 延迟 = 看起来像人 = 不会被检测
```

服务端可以看任务序列、产出、账号历史和其他关联数据。延迟随机化只能减少最明显的固定模式，
且必须用真实审计数据校准，不能伪造成“人类证明”。

### 2.6 其他游戏 bot 检测研究

- [Game Bot Detection Based on Avatar Trajectory](https://doi.org/10.1007/978-3-540-89222-9_11)；
- [Online Game Bot Detection in FPS Game](https://doi.org/10.1007/978-3-319-13356-0_38)；
- [A survey and categorization of anomaly detection in online games](https://doi.org/10.13089/jkiisc.2015.25.5.1097)。

这些研究支持一个保守结论：检测可以从轨迹、事件序列、异常统计、行为模式多个角度做，
不存在可验证的“通用人类化参数”。

## 3. 公开数据的现实

### 有公开论文，但很少有可直接用于本项目的公开数据集

| 数据/论文 | 可获得性 | 对本项目的适用性 |
|---|---|---|
| NGUARD | 论文公开，生产数据未公开 | 说明行为检测架构，不能直接训练 |
| Multimodal MMORPG bot detection | 论文开放，公司数据未公开 | 说明重复任务/经济特征，不能直接训练 |
| 鼠标轨迹 bot detection | 部分研究有数据集/代码 | 不是 Android 触屏、不是本游戏 |
| Play Integrity | API 文档公开 | 设备完整性信号，不是行为训练数据 |
| Onmyoji 具体风控规则 | 不公开 | 无法从公开资料推导 |

因此，不能用一个外部鼠标数据集或通用“人类鼠标轨迹模型”来证明本项目安全。更有价值的
数据是**自己账号的可审计操作记录**，用于发现异常和做保守限制，而不是训练规避模型。

## 4. 本项目应采集的风险数据

采集原则：

```text
只采集本系统自己的操作审计
不 hook 游戏进程
不读取游戏私有内存
不采集/上传与风控无关的个人数据
按账号隔离，设置保留期
```

建议事件/指标：

```text
session_started_at / ended_at
actions_per_minute
same_target_repeat_count
coordinate_variance
inter_action_delay_p50/p95
page_dwell_time
unknown_page_rate
verification_page_seen
warning_page_seen
task_duration
actions_per_task
restart_count (应为 0)
login_count (应为 0)
concurrent_accounts_on_same_device (应为 0)
device_online_state
approval_pending_time
safety_pause_count / reason
```

可选的人工基线：

```text
由人自己操作同一账号、同一设备、同样任务若干次
只记录时间/页面变化/操作类型
不把人工基线用于训练“绕过检测”，只用于：
  1. 校准会话长度/停顿
  2. 发现自动化行为与人工差异过大的地方
  3. 设定更保守的安全阈值
```

## 5. 对方案的直接影响

### 5.1 不做“反检测”承诺

产品文案和设计文档应改为：

```text
受监督、低频率、可暂停、人工确认的操作代理
```

而不是：

```text
防封、过检测、拟人化引擎
```

后者既无法证明，也会诱导继续加码对抗。

### 5.2 优先降低行为风险，而不是隐藏行为

```text
默认观察
人工批准高风险动作
任务硬超时
会话休息
每日活跃上限
随机窗口
未知/验证页面立即暂停
不自动登录/重启
不在设备端安装额外服务
```

### 5.3 发现风险信号立即停止

```text
出现 warning / verification / 限制提示
页面长时间无变化
动作后页面不验证
连续失败
同一目标重复
设备/账号行为异常
```

停止优先于“再试一次”。不尝试自动处理验证码、人脸、实名或处罚页面。

### 5.4 多账号关联按最保守处理

同一设备、同一 IP、同一时段、相似操作序列、相似任务节奏可能形成账号关联。第一版：

```text
不做同设备多账号并行
不做多账号同节奏启动
每个账号独立暂停/独立配额
不自动切换账号
```

## 6. 什么时候应该停止这个项目方向

如果出现以下任一情况，不应继续用“更像人”的参数调优：

```text
游戏明确出现警告/验证/限制
账号被处罚
设备完整性检查阻止运行
任何方案需要 root/隐藏/注入/绕过验证码
需要伪造传感器、触摸压力或设备指纹
需要模拟人工完成实名/人臉/验证码
```

这些已经越过“低风险辅助操作”的边界，应该停止自动化并人工接管。

## 7. 参考来源

- [NGUARD: A Game Bot Detection Framework for NetEase MMORPGs](https://doi.org/10.1145/3219819.3219925)，KDD 2018；
- [Multimodal game bot detection using user behavioral characteristics](https://doi.org/10.1186/s40064-016-2122-8)，SpringerPlus 2016；
- [Game Bot Detection Based on Avatar Trajectory](https://doi.org/10.1007/978-3-540-89222-9_11)；
- [Online Game Bot Detection in FPS Game](https://doi.org/10.1007/978-3-319-13356-0_38)；
- [BeCAPTCHA-Mouse: Synthetic mouse trajectories and improved bot detection](https://doi.org/10.1016/j.patcog.2022.108643)；
- [Learning Human Behavior for Bot Detection: A Perspective on Mouse Movement](https://doi.org/10.1109/cac59555.2023.10451138)；
- [Web Bot Detection Using Mouse Movement](https://doi.org/10.23919/jnic58574.2023.10205593)；
- [Log-normal Distributions across the Sciences](https://doi.org/10.1641/0006-3568(2001)051[0341:LNDATS]2.0.CO;2)；
- [Log-normal statistics in e-mail communication patterns](https://arxiv.org/abs/physics/0605027)；
- [Android Play Integrity API](https://developer.android.com/google/play/integrity/overview)；
- [uiautomator2 README](https://github.com/openatx/uiautomator2)；
- [UI-TARS](https://github.com/bytedance/UI-TARS)（验证/CAPTCHA 滥用和模型限制提示）；
- [Playwright Auto-waiting](https://playwright.dev/docs/actionability)、
  [Playwright Trace Viewer](https://playwright.dev/docs/trace-viewer)（失败轨迹与动作前后快照）。
