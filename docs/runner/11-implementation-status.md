# Runner 实施状态

> 更新：2026-12-18

## 已完成

### Phase 0：控制面/数据面拆分

- Runner 作为独立进程 `python -m runner.service` 运行；
- OAS server 默认关闭（`OAS_SUPERVISED=0`、`OAS_ENABLED=0`）；
- Gateway 只提供控制 API 和 UI；
- SQLite 保存控制、账号、事件、动作、审批和请求状态。

### Phase 1：观察模式

- ADB raw 截图，12 字节 header 校验、长度校验、黑帧拒绝；
- `DeviceActor` 对同一 serial 串行化操作；
- OAS 页面模板和 ROI 直接导入，不做二次校准；
- 支持 OpenCV 归一化模板匹配；无 OpenCV 时退回固定 ROI 的 Pillow 匹配；
- `GET /api/runner/accounts/{aid}/screenshot` 只读最新观察帧；
- Runner 控制台：状态、账号启停、开始观察、暂停、恢复、急停、安全恢复、
  事件、动作记录、截图。

当前导入的 OAS 页面：

```text
page_login
page_main
page_guild
page_reward
page_mail
page_daily
```

### Phase 2：单步人工动作

已实现但默认关闭：

- 仅允许 `observe` / `assist` 模式；
- `assist` 需要 `RUNNER_ACTIONS_ENABLED=1`；
- 动作只来自 `gateway/runner/assets/actions.json`；
- 提议动作时重新截图、识别页面、模板定位目标；
- 先写 `runner_approvals`，**不直接执行**；
- 人工通过 API/UI 批准后，Runner 再检查页面和目标是否未变化；
- 在 OAS 模板矩形内取中心加少量像素抖动，不点击矩形外；
- 点击后按 `expect.page` 验证，超时未到达预期页面则
  `PAUSED_SAFETY`；
- 审批有 TTL；过期自动失效并安全暂停；
- 每次动作写 `runner_actions` 审计，包含页面前后、结果、耗时、
  截图路径。

当前配置的低风险动作：

```text
main_goto_daily  page_main -> page_daily
daily_back       page_daily -> page_main
```

这些按钮和 ROI 直接来自 OAS：

```text
I_MAIN_GOTO_DAILY
I_UI_BACK_YELLOW
```

## 默认安全开关

```text
OAS_ENABLED=0
RUNNER_ENABLED=1
RUNNER_ACTIONS_ENABLED=0
process_enabled=0
账号 enabled=0
```

启用 assist 需要同时满足：

```text
RUNNER_ACTIONS_ENABLED=1
process_enabled=1
账号 enabled=1
账号 mode=assist
动作经过人工批准
```

任何一步不满足都不会执行 tap。

## 接口

控制：

```text
GET  /api/runner/status
POST /api/runner/process
POST /api/runner/emergency-stop
POST /api/runner/emergency-resume
```

账号：

```text
GET  /api/runner/accounts
GET  /api/runner/accounts/{aid}
POST /api/runner/accounts/{aid}/enable
POST /api/runner/accounts/{aid}/disable
POST /api/runner/accounts/{aid}/mode
POST /api/runner/accounts/{aid}/start
POST /api/runner/accounts/{aid}/pause
POST /api/runner/accounts/{aid}/resume
POST /api/runner/accounts/{aid}/safety-resume
GET  /api/runner/accounts/{aid}/events
GET  /api/runner/accounts/{aid}/actions
GET  /api/runner/accounts/{aid}/screenshot
```

单步人工动作：

```text
GET  /api/runner/actions
POST /api/runner/accounts/{aid}/actions/request
GET  /api/runner/accounts/{aid}/approvals
POST /api/runner/accounts/{aid}/approvals/{approval_id}
```

## 尚未完成

- 尚未在真机执行过动作；只做了模拟设备和单元测试；
- 没有多步 Playbook；
- 没有自动重试；
- 没有 OCR/VLM 辅助识别；
- 没有异常页面/验证页面的完整资产集合；
- 没有会话/每日配额统计和自动冷却；
- 没有视频/连续帧回放；
- 没有动作执行前的人工确认二次口令。

在启用 `RUNNER_ACTIONS_ENABLED=1` 前，应先完成真机 observe 验证和
至少一轮人工单步动作演练。
