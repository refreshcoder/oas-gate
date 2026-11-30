"""处方动作 → 执行面的映射。

关键认识：**处方动作不是都能由 gateway 执行**。

| 动作 | gateway 能做什么 | 说明 |
|---|---|---|
| `restart_emulator` / `restart_game` / `open_emulator` | 重启 OAS 脚本进程 | 进程重启后 OAS 自己会重新拉起模拟器/游戏 |
| `reconnect` | 重启 OAS 脚本进程 | 同上：重新初始化设备连接 |
| `resume` / `retry` | 重启 OAS 脚本进程 | 从中断处重新进入调度循环 |
| `skip` / `stop_today` | 停止 OAS 脚本进程 | 放弃本次任务 |
| `view_screenshot` / `scan` / `rescan` | **不执行** —— 只返回证据位置 | 不是"执行"动作，是"看证据" |
| `switch_device` / `switch_routine` / `edit_routine` / `disable_task` | **不执行** —— 需要改配置 | 属于配置写操作（M2），gateway 不该越界 |
| `open_config` | **不执行** —— 前端导航 | 纯 UI 动作 |

设计原则：**gateway 只在「重启/停止 OAS 进程」这件事上有能力，其余不假装能做。**
不能执行的动作返回 `executed: false` 并给出人话原因，而不是静默改个状态糊弄过去。
"""
from __future__ import annotations

# gateway 可以真正执行的动作 -> 执行方式
PROCESS_ACTIONS: dict[str, str] = {
    "reconnect": "restart",
    "retry": "restart",
    "resume": "restart",
    "restart_game": "restart",
    "restart_emulator": "restart",
    "open_emulator": "restart",
    "skip": "stop",
    "stop_today": "stop",
}

# 动作的中文名：**单一来源**。
# 前端 notifications.ts、AI prompt、归因文案都从这里对（前端有自己的一份镜像，
# 改这里时记得同步 web/src/lib/notifications.ts 的 ACTION_LABELS）。
ACTION_LABELS: dict[str, str] = {
    "reconnect": "重连模拟器",
    "retry": "重试",
    "resume": "继续",
    "restart_game": "重启游戏",
    "restart_emulator": "重启模拟器",
    "open_emulator": "打开模拟器",
    "skip": "跳过本次",
    "stop_today": "今天停用",
    "view_screenshot": "看截图",
}


# 不是执行动作，或需要能力之外的动作 -> 人话说明
NON_EXECUTABLE: dict[str, str] = {
    "view_screenshot": "这是查看证据的动作，不需要执行；请打开日志与截图",
    "rescan": "重新扫描需要在引擎内完成，请重启任务",
    "switch_device": "切换设备需要修改配置，暂不支持自动执行",
    "switch_routine": "切换方案需要修改配置，暂不支持自动执行",
    "edit_routine": "编辑方案请到配置页",
    "disable_task": "停用任务需要修改配置，暂不支持自动执行",
    "open_config": "请到配置页查看",
    "use_recommended": "套用推荐值需要写入配置，暂不支持自动执行",
    "later": "已延后，无需执行",
}


def plan(act: str) -> tuple[str | None, str | None]:
    """返回 (执行方式, 不能执行的原因)。恰有一个非 None。"""
    if act in PROCESS_ACTIONS:
        return PROCESS_ACTIONS[act], None
    return None, NON_EXECUTABLE.get(act, "该动作无法由后台执行")
