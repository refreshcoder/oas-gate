# OAS/OASGate 资源复用清单

## 1. 复用原则

```text
复用资产、算法、配置和历史数据
不复用无限循环、自动重启和设备端额外服务
复制源码前检查 OAS 仓库许可证与依赖约束
```

## 2. 保留 OASGate 资源

### 控制台和账号管理

现有：

```text
gateway/main.py
web/src/
账号发现与 config/*.json
SQLite 数据库
WebSocket 事件流
```

用途：

```text
账号墙
账号配置读取
账号暂停/恢复
故障和运行记录
审计展示
```

需要改造：

```text
OAS 自动启动关闭
状态投影改为 runner_* 数据
新增观察/审批/动作面板
```

### 事件和错误归属

保留已有原则：

```text
origin=process / request / global
账号错误和全局错误分离
每账号独立暂停
事件持久化
```

新 Runner 每个账号有明确上下文，不再需要从日志前缀猜账号。

## 3. OAS 设备经验

可参考/移植：

| OAS 位置 | 可复用内容 | 不可复用 |
|---|---|---|
| `module/device/method/adb.py` | ADB 连接、`screencap` 原始截图、命令封装 | `Device` 自动恢复/重启 |
| `module/device/connection.py` | 连接检查、设备列表、序列号 | 自动重连整套逻辑 |
| `module/device/screenshot.py` | 横竖屏/尺寸校验经验 | 固定截图循环 |
| `module/device/app_control.py` | 应用状态检查思路 | 自动 force-stop/monkey 启动 |
| `module/device/method/droidcast.py` | 了解旧截图通道和错误形态 | DroidCast 默认通道 |

外部校准见 [02-device-layer.md](./02-device-layer.md)：

- [ADB](https://developer.android.com/tools/adb) 官方文档；
- [scrcpy](https://github.com/Genymobile/scrcpy) 的低延迟能力作为未来选项；
- [uiautomator2](https://github.com/openatx/uiautomator2) 的设备端 APK/路径风险作为不采用理由。

## 4. 图像和 OCR 资源

### 图片资产

OAS 仓库约有 1,946 张 PNG，分布在：

```text
tasks/GameUi/
tasks/Component/
tasks/Restart/login/
tasks/DemonEncounter/
...
```

可复用：

```text
页面模板
按钮模板
弹窗模板
OCR ROI 参考
奖励/结算页面模板
```

必须重新校准：

```text
阈值
ROI
分辨率适配
安全点击区域
目标唯一性
负样本误报
```

不能直接沿用：

```text
旧固定坐标
旧 task 的盲点流程
旧无限 wait 逻辑
旧自动弹窗处理
```

### `learned-closers`

`tasks/GameUi/additional/learned` 的模板可以成为未来弹窗识别的训练/资产来源；在新 Runner
中只能触发“暂停/人工确认”，不能自动无限兜底关闭。

### OCR

OAS 的：

```text
module/ocr/
module/base/
```

提供模板/OCR 算法参考。外部校准使用：

- [OpenCV Template Matching](https://docs.opencv.org/4.13.0/d4/dc6/tutorial_py_template_matching.html)
- [RapidOCR](https://github.com/RapidAI/RapidOCR)

RapidOCR 是离线 ONNX 中文 OCR 的可选候选，但第一版优先模板匹配；OCR 需要单独做准确率、
延迟和模型许可证验证。

## 5. OAS 任务脚本的复用边界

```text
tasks/Restart/login.py
tasks/DemonEncounter/script_task.py
tasks/KekkaiUtilize/script_task.py
```

只能作为流程参考：

```text
页面名称
按钮语义
动作顺序
预期页面
奖励/结算 OCR 语义
```

不能作为运行时复用：

```text
while True
RequestHumanTakeover 自动退出/重启
自动 APP RESTART
无限 Boss Gathering
定点盲戳
```

新实现必须把这些行为改写为：

```text
声明式步骤
前置观察
动作后验证
硬超时
失败暂停
```

## 6. 不复用的组件

| 组件 | 原因 |
|---|---|
| OAS `script.py` / scheduler | 无限循环、单任务占满调度、自动重启 |
| OAS `main_manager` / `script_process` | 自动拉起脚本、共享父进程身份 |
| OAS `RequestHumanTakeover` 行为 | 失败后重启放大风险 |
| OAS Notifier（当前 `serverchan3`） | 当前 provider 初始化失败，重复刷错误；改用 Gateway 通知 |
| OAS 设备自动恢复 | 自动重启游戏/清理数据不符合安全边界 |
| DroidCast_raw 默认通道 | 已观察 HTTP 500 文本被当图片解析的故障 |
| uiautomator2 设备端 APK | 额外设备端组件和路径扫描风险 |
| 全自动登录/重启 | 高风险动作，人工接管 |

## 7. 可复用资产的目录建议

```text
runner/
  assets/
    pages/          # 从 OAS 校准后的页面模板
    buttons/        # 从 OAS 校准后的按钮模板
    popups/         # learned closers/弹窗模板
    ocr/            # OCR ROI 配置
  playbooks/
    observe.yaml
    claim_mail.yaml
    collect_rewards.yaml
```

资产引入规则：

```text
每张图片有 source、版本、目标分辨率、阈值、负样本记录
每次引入生成离线测试报告
无来源/无测试的图片不得进入生产
```

## 8. 外部参考与校准

- [OpenCV Template Matching](https://docs.opencv.org/4.13.0/d4/dc6/tutorial_py_template_matching.html)
  用于模板方法、响应矩阵和阈值概念；
- [RapidOCR](https://github.com/RapidAI/RapidOCR) 用于离线 OCR 候选；
- [ADB](https://developer.android.com/tools/adb)、[scrcpy](https://github.com/Genymobile/scrcpy)、
  [uiautomator2](https://github.com/openatx/uiautomator2) 用于设备接入取舍；
- [UI-TARS](https://github.com/bytedance/UI-TARS) 和
  [OmniParser](https://github.com/microsoft/OmniParser) 用于判断视觉模型只做辅助；
- [Playwright Auto-waiting](https://playwright.dev/docs/actionability) 用于把旧流程改写为
  前置检查和后置验证。

## 9. 结论

```text
可以复用的资源：控制台、配置、ADB 经验、图像资产、模板/OCR 算法、历史日志
必须重写：控制流、调度、重试、超时、重启、审批、安全闸门
禁止复用：无限循环、自动重启、设备端额外 APK、DroidCast_raw 默认截图、失效通知
```
