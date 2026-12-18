# 视觉与页面状态识别

## 1. 目标

视觉层只回答三个问题：

```text
现在是哪个页面？
目标按钮是否存在且可操作？
动作后是否真的到达预期页面？
```

它不决定“要不要自动执行”；执行由安全闸门和审批模式决定。

## 2. 分层策略

```text
第一层：页面/按钮模板匹配
第二层：OCR 文字确认
第三层：VLM 解释未知页面（可选，仅建议）
```

默认路径必须能只靠第一层工作；OCR 和 VLM 失败不能导致动作继续。

## 3. 页面模型

页面定义建议使用 YAML：

```yaml
id: page_mail
resolution: [1280, 720]
required:
  - id: page_mail_title
    asset: pages/page_mail_title.png
    roi: [0, 0, 1280, 120]
    threshold: 0.90
optional:
  - id: button_read_all
    asset: buttons/button_read_all.png
    roi: [900, 500, 300, 200]
    threshold: 0.88
    safe_rect: [940, 540, 220, 100]
actions:
  - button_read_all
```

### 初始页面集合

```text
page_login            只识别，停止自动动作
page_main             可进入低风险 Playbook
page_reward           只执行明确领奖步骤
page_mail             低风险候选
page_mail_detail      低风险候选
page_guild            只观察
page_friend_list      只观察
page_demon_encounter  不在第一版自动操作
page_unknown          立即暂停
page_warning          立即暂停并通知
page_verification     立即暂停并通知
```

## 4. 识别置信度

```text
>= 0.85      可作为低风险动作的识别依据
0.70–0.85    必须人工确认
< 0.70       视为未知/低置信，暂停
多个页面同时高分  视为歧义，暂停
```

置信度不是概率保证；阈值必须用真实截图和负样本校准，而不是凭感觉设置。

### 负样本要求

每个页面至少覆盖：

```text
明亮页面
暗色页面
夜间/活动背景
弹窗遮挡
加载中
动画帧
相似但不同的页面
```

至少记录误报率；高于阈值也不允许进入动作，必须再次确认目标按钮。

## 5. Actionability 检查

参考 [Playwright Auto-waiting](https://playwright.dev/docs/actionability) 的思路，视觉版
动作前检查：

```text
目标存在
目标在安全 ROI 内
目标连续帧稳定
目标没有被高优先级弹窗遮挡
目标属于当前白名单页面
当前页面不是 loading/未知/验证页面
```

与 Playwright 不同，游戏没有 DOM；无法确认“enabled”时不能猜测，应进入人工确认或暂停。

## 6. 截图与识别流水线

```text
DeviceActor.screenshot()
  → Frame 校验（尺寸/格式/非截断）
  → 页面模板匹配（ROI 优先，避免全屏暴力搜索）
  → 可选 OCR
  → PageResult
  → 安全闸门/审批
```

### 性能策略

```text
相同截图哈希在短 TTL 内复用
只对当前页面必要 ROI 做模板匹配
不每帧对所有 1946 张图片做全屏匹配
OCR 只对候选文字区域执行
VLM 只对未知/人工请求执行
```

## 7. OCR 和 VLM

### OCR

候选引擎：[RapidOCR](https://github.com/RapidAI/RapidOCR)。

- 离线 ONNX 推理；
- 支持中英文；
- Apache-2.0；
- 适合文字按钮、奖励数量、邮件标题等确认。

第一版不把 OCR 作为启动依赖，先完成模板/页面白名单；需要 OCR 时单独引入并测量延迟。

### VLM

参考 [UI-TARS](https://github.com/bytedance/UI-TARS) 和
[OmniParser](https://github.com/microsoft/OmniParser)。

UI-TARS 的公开 README 说明其存在：

```text
幻觉
计算资源需求
对游戏场景的适配限制
误用和验证码风险
```

因此 VLM 在本方案中：

```text
只能输出结构化建议或页面解释
输出必须通过 schema 校验
不能直接生成设备命令
不能自动执行 high/medium risk 动作
不可用时主流程继续使用模板/OCR
```

## 8. 安全边界和失败处理

```text
截图失败 → 最多重试一次 → 暂停
未知页面 → 暂停
页面歧义 → 暂停
按钮不稳定 → 暂停或人工确认
出现 warning/verification → 立即暂停并通知
OCR 超时 → 当前步骤失败，不得点击
VLM 超时/异常 → 忽略建议，不得点击
```

禁止把未知页面映射成就近页面，也禁止让模型自由生成坐标后直接执行。

## 9. 资产治理

复用 OAS 图片资产时，每个资产记录：

```text
source: OAS 文件路径
version
目标分辨率
threshold
safe_rect
负样本记录
校准日期
```

每次游戏更新后运行页面回归：

```text
旧资产是否仍匹配
新截图是否被误判
未知页面是否保持 unknown
```

## 10. 外部参考与校准

- [OpenCV Template Matching](https://docs.opencv.org/4.13.0/d4/dc6/tutorial_py_template_matching.html)：
  `matchTemplate` + 归一化方法 + 阈值 + 多目标检测；
- [RapidOCR](https://github.com/RapidAI/RapidOCR)：离线中文 OCR 候选；
- [UI-TARS](https://github.com/bytedance/UI-TARS)：能力与幻觉/成本/游戏适配限制；
- [OmniParser](https://github.com/microsoft/OmniParser)：纯视觉屏幕解析的参考，不作为 MVP 依赖；
- [Playwright Auto-waiting](https://playwright.dev/docs/actionability)：动作前检查与超时失败模型。

## 11. 验收点

```text
主页面/邮件/奖励页面识别有真实验证集
未知页面 100% 返回 unknown 并暂停
暗色/动画/弹窗负样本不会误触发动作
模板匹配只匹配当前白名单页面
VLM 不能绕过安全闸门
识别失败不会产生点击
```
