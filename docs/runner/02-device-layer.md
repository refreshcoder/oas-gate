# 设备层：ADB Transport 与 DeviceActor

## 1. 设计原则

```text
只做最小设备能力
不做自动恢复
不做设备端额外组件
所有命令可超时、可取消、可审计
同一 serial 严格串行
```

## 2. 为什么不默认使用 scrcpy/uiautomator2

### scrcpy

[scrcpy](https://github.com/Genymobile/scrcpy) 的 README 描述其低延迟镜像、30–120fps、
设备端无残留等优势，适合“实时观察/人工接管”的未来模式。但 MVP 不默认接入：

- 需要额外的 PC 端连接和视频链路；
- 需要控制协议、分辨率、帧率、断线重连；
- 在本项目当前风险优先的目标下，先证明最朴素的 ADB 链路稳定。

可在后续“只观察、人工接管”阶段以独立开关评估。

### uiautomator2

[uiautomator2](https://github.com/openatx/uiautomator2) 依赖设备端 APK/服务，且 README
明确提到设备若扫描 `/data/local/tmp` 的风控软件会遇到路径风险。当前方案不向游戏设备
额外部署 APK，避免：

```text
设备端服务崩溃/权限弹窗
扫描或安全软件识别
服务端版本不兼容
额外的常驻进程
```

因此 MVP 只使用 ADB。

## 3. DeviceTransport 接口

```python
class DeviceTransport(Protocol):
    serial: str

    def state(self) -> DeviceState: ...
    def screenshot(self) -> Frame: ...
    def tap(self, x: int, y: int, *, reason: str = "") -> None: ...
    def swipe(self, x1: int, y1: int, x2: int, y2: int, duration_ms: int) -> None: ...
    def back(self) -> None: ...
    def close(self) -> None: ...
```

### 设备状态

```text
ONLINE
OFFLINE
UNAUTHORIZED
NO_PERMISSION
UNSTABLE
```

只用于决定是否暂停；**不自动修复设备**。

## 4. ADB 截图

### 命令

```text
adb -s <serial> exec-out screencap
```

当前环境中原始截图的实测样本：

```text
目标大小：约 3.6MB / 1280x720
耗时：约 80ms
```

PNG 截图 `screencap -p` 约 300ms，只作为诊断或显式备选，不作为默认高频路径。

### Frame 校验

每次截图必须验证：

```text
子进程退出码为 0
输出长度符合设备分辨率
宽高在预期范围
像素格式/字节数匹配
不是全黑帧（除非页面明确允许黑屏）
截图时间和设备状态有效
```

失败处理：

```text
第一次失败 → 记录并重试一次（随机 0.8–2.0s）
第二次失败 → 当前账号 PAUSED_SAFETY
绝不将错误文本、HTML、截断数据当图片
绝不自动重启游戏
```

### 不默认使用的截图通道

| 方法 | 状态 | 原因 |
|---|---|---|
| ADB raw | 默认 | 已验证约 80ms，无设备端 APK |
| ADB PNG | 诊断/降级 | 约 300ms，体积大 |
| DroidCast_raw | 禁用/实验 | 曾返回 HTTP 500 错误文本，导致 `ImageTruncated` 循环 |
| uiautomator2 | 不采用 | 需要设备端 APK |
| scrcpy | 未来可选 | 低延迟镜像，但引入连接和视频链路 |

## 5. DeviceActor

每个 serial 创建一个串行 actor：

```text
MAVEL → serial 192.168.1.206 → DeviceActor-206
LEVEL → serial 192.168.1.207 → DeviceActor-207
```

规则：

```text
同一时刻只允许一个 screenshot/tap/swipe/back
动作队列有取消信号
每个命令独立超时
超时后杀子进程并清理
队列长度上限，防止动作积压
设备离线时清空待执行动作并暂停账号
```

禁止：

```text
同一设备多账号并发
多个 worker 直接调用 adb
在未确认上一动作结果前继续点击
```

## 6. 输入动作

### tap

```text
adb -s <serial> shell input tap <x> <y>
```

约束：

```text
坐标必须是整数
坐标必须在目标按钮安全区域
不能执行页面外坐标
不能连续高频点击同一目标
动作前必须通过安全闸门
```

### swipe

```text
adb -s <serial> shell input swipe x1 y1 x2 y2 duration_ms
```

只允许页面定义的滚动/返回手势；不允许任意路径脚本。

### back

```text
adb -s <serial> shell input keyevent 4
```

只作为明确白名单动作使用，不能用于“盲退出所有弹窗”。

### 禁止的能力

```text
force-stop 游戏
monkey 启动游戏
pm clear
am force-stop
任意 shell 命令
修改系统设置
自动授予权限
修改剪贴板
```

这些动作即使未来需要，也必须由人工执行或单列高风险模块，不能隐藏在日常 Playbook 中。

## 7. 延迟与观测

每次命令记录：

```text
serial
transport 方法
开始时间
结束时间
耗时
退出码
stdout 长度/校验结果
错误类别
是否被取消
```

指标建议：

```text
screenshot_p50 / p95 / p99
tap_p50 / p95
action_timeout_rate
device_offline_rate
frame_validation_failure_rate
```

目标（以当前环境为基准，后续用 1000 次采样校准）：

```text
screenshot p95 ≤ 150ms
tap p95 ≤ 250ms
单动作超时 ≤ 5s
```

## 8. 与 OpenCV/Playwright 的校准

- [OpenCV Template Matching](https://docs.opencv.org/4.13.0/d4/dc6/tutorial_py_template_matching.html)
  说明模板匹配返回响应矩阵，适合用归一化方法和阈值定位目标；设备层不直接依赖匹配算法，
  只接收安全区域内的坐标。
- [Playwright Auto-waiting](https://playwright.dev/docs/actionability) 的“可见、稳定、可接收
  事件”检查在视觉层用模板和连续帧稳定性近似；设备层只执行已经通过检查的动作。

## 9. 验收点

```text
任意时刻同一 serial 只有一个 ADB 命令
截图失败不会产生点击
设备离线不会重启任何进程
原始截图校验失败能可靠识别
不存在设备端 APK 自动安装/推送
单个动作超时后能取消并记录
```
