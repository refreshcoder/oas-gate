"""日志 → 结构化事件（按 OAS 真实源码校准）。

证据来源（`refreshcoder/OnmyojiAutoScript` @ 69b7ca1a）：

| 出处 | 日志文本 | 映射 |
|---|---|---|
| `script.py:703` | `Scheduler: Start task `Orochi`` | `task.started` |
| `script.py:711` | `Scheduler: End task `Orochi`` | `task.finished` |
| `script.py:706` + `logger.hr(task, level=0)` | `═══════` / `──── OROCHI ────` / `═══════` | （分隔线，忽略，不单独成事件） |
| `module/logger.py:303` `hr(title, level=3)` | `<<< TITLE >>>` | 子步骤，记为 `log`（降噪） |
| `module/logger.py:303` `hr(title, level=2)` | `──── TITLE ────` + `TITLE` | 子步骤，记为 `log` |
| `script.py:722` | `Task `X` failed 3 or more times.` | `error` + `state.changed → NEEDS_HUMAN` |
| `script.py:727` | `Request human takeover` | `error`（MANUAL 接管） |
| `module/exception.py` | `EmulatorNotRunningError` / `GameStuckError` / `GameBugError` / `GameNotRunningError` / `GamePageUnknownError` | 对应错误码 |

注意 `logger.hr(title)` 的默认 level 是 **3**（`<<< TITLE >>>`），
不是 `====` 分隔线；早期版本按 `====` 解析会漏掉绝大多数任务边界。
"""
from __future__ import annotations

import re

# ---- 任务边界（最高置信度，来自 script.py 的固定格式）----
_TASK_START = re.compile(r"Scheduler: Start task `([^`]+)`")
_TASK_END = re.compile(r"Scheduler: End task `([^`]+)`")

# ---- 失败 / 接管 ----
_FAIL_3X = re.compile(r"Task `([^`]+)` failed (\d+) or more times")
_TAKEOVER = re.compile(r"Request human takeover", re.I)

# OAS 保存错误截图：script.py:115-116 先打「保存详细错误的日志和截图到路径:」，
# 下一行才是路径。真实日志形态：
#   保存详细错误的日志和截图到路径:
#   /app/OnmyojiAutoScript/log/error/1794326426183
_SCREEN_DIR_MARK = re.compile(r"保存详细错误的日志和截图到路径")
_SCREEN_DIR_PATH = re.compile(r"^(/\S+|\S*log/error/\d+)\s*$")


def match_screen_dir(text: str) -> str | None:
    """从单独一行里认出错误截图目录（绝对路径）。"""
    m = _SCREEN_DIR_PATH.match((text or "").strip())
    if m:
        p = m.group(1)
        if "log/error/" in p or p.startswith("/app/"):
            return p.rstrip("/")
    return None


def is_screen_dir_marker(text: str) -> bool:
    """「保存详细错误的日志和截图到路径:」这一行本身。"""
    return bool(_SCREEN_DIR_MARK.search(text or ""))

# ---- rich 装饰线（hr），要去掉，避免污染文本与误判 ----
_DECOR_LINE = re.compile(r"^[═─—=\-]{6,}$")
_DECOR_INLINE = re.compile(r"^[═─—=\-]{4,}\s*(.+?)\s*[═─—=\-]{4,}$")
_HR3 = re.compile(r"^<<<\s*(.+?)\s*>>>$")
# rich markup：只剥离**已知样式名**，避免把 OAS 自己的 attr() 输出 `[Config] oas1` 吃掉
_RICH_STYLES = (
    "bold|italic|underline|reverse|strike|blink|dim|blink2|conceal|"
    "black|red|green|yellow|blue|magenta|cyan|white|"
    "bright_black|bright_red|bright_green|bright_yellow|bright_blue|"
    "bright_magenta|bright_cyan|bright_white|"
    "on \\w+|reset|none"
)
_RICH_TAG = re.compile(rf"\[/?(?:{_RICH_STYLES})\]", re.I)

# ---- 异常类名 → 契约错误码 ----
_EXC_RULES = [
    ("EmulatorNotRunningError", "EMULATOR_UNREACHABLE"),
    ("GameStuckError", "GAME_CRASHED"),
    ("GameTooManyClickError", "GAME_CRASHED"),
    ("GameBugError", "GAME_CRASHED"),
    ("GameNotRunningError", "GAME_CRASHED"),
    ("GamePageUnknownError", "UNKNOWN_SCREEN"),
    ("MapDetectionError", "UNKNOWN_SCREEN"),
    ("MapWalkError", "UNKNOWN_SCREEN"),
    ("CampaignEnd", "RESOURCE_EMPTY"),
    ("CampaignNameError", "CONFIG_INVALID"),
]
_TEXT_RULES = [
    # 设备/模拟器类（真实日志核实：script.py 的 DEVICE 段会打
    # "No available device found, auto device detection cannot work"）
    (re.compile(r"no available device|device not found|未检测到设备|没有可用设备", re.I),
     "EMULATOR_UNREACHABLE"),
    (re.compile(r"list_package\(\) failed|connect failed|adb.*fail", re.I),
     "EMULATOR_UNREACHABLE"),
    (re.compile(r"not logged in|窗口不存在|Client window gone", re.I), "GAME_CRASHED"),
    (re.compile(r"网络|network|连接超时|timeout", re.I), "NETWORK"),
    (re.compile(r"体力|门票|资源.*(不足|耗尽)|overflow", re.I), "RESOURCE_EMPTY"),
    (re.compile(r"配置|config.*(invalid|错误|非法)", re.I), "CONFIG_INVALID"),
]

_ACTIONS = {
    "EMULATOR_UNREACHABLE": ["reconnect", "open_emulator", "switch_device"],
    "GAME_CRASHED": ["restart_game", "restart_emulator"],
    "UNKNOWN_SCREEN": ["view_screenshot", "skip", "rescan"],
    "RESOURCE_EMPTY": ["stop_today", "switch_routine"],
    "ACTIVITY_ENDED": ["disable_task", "edit_routine"],
    "NETWORK": ["retry", "later"],
    "CONFIG_INVALID": ["open_config", "use_recommended"],
    # 错误码 HUMAN_TAKEOVER：引擎主动要求人工介入。
    # 注意它**不是**状态值 NEEDS_HUMAN —— 后者是 state.changed 的 to 值。
    # 之前把状态名当错误码用属于语义重载，会让"改状态机"和"改错误码"互相牵连。
    "HUMAN_TAKEOVER": ["view_screenshot", "resume", "skip"],
}


def _clean(msg: str) -> tuple[str, bool]:
    """返回 (有效文本, 是否装饰行)。"""
    m = _RICH_TAG.sub("", msg).strip()
    if _DECOR_LINE.match(m):
        return "", True
    mm = _DECOR_INLINE.match(m)
    if mm:
        return mm.group(1).strip(), False
    h3 = _HR3.match(m)
    if h3:
        return h3.group(1).strip(), False
    return m, False


def classify(level_name: str, msg: str) -> list[tuple[str, dict]]:
    raw = (msg or "").strip()
    if not raw:
        return []
    lvl = (level_name or "").lower()

    # 1) 任务边界——必须在去装饰之前判断（格式固定且唯一）
    m = _TASK_START.search(raw)
    if m:
        return [("task.started", {"task": m.group(1), "plan_next_run": None})]
    m = _TASK_END.search(raw)
    if m:
        return [("task.finished", {"task": m.group(1), "result": "ok", "duration_s": None})]

    text, decor = _clean(raw)
    if decor or not text:
        return []      # 纯装饰线，不产生事件

    out: list[tuple[str, dict]] = []

    # 2) 连续失败 / 人工接管（OAS 的两个关键信号）
    m = _FAIL_3X.search(text)
    if m:
        task = m.group(1)
        out.append(("error", {
            "code": "HUMAN_TAKEOVER",
            "hint": f"任务 {task} 连续失败 {m.group(2)} 次，需要人工处理",
            # 结构化字段：gateway 用它渲染「人话」文案，不必从中文 hint 里正则抠
            "task": task, "times": int(m.group(2)),
            "actions": _ACTIONS["HUMAN_TAKEOVER"], "retryable": False,
            "raw": text[:2000],
        }))
        out.append(("state.changed", {"from": "RUNNING", "to": "NEEDS_HUMAN",
                                      "by": "engine", "reason": f"{task} 连续失败"}))
    elif _TAKEOVER.search(text):
        out.append(("error", {
            "code": "HUMAN_TAKEOVER", "hint": text[:300],
            "actions": _ACTIONS["HUMAN_TAKEOVER"], "retryable": False, "raw": text[:2000],
        }))

    # 3) 异常类名 / 错误关键词
    #    只有 ERROR/CRITICAL 才产生 error 事件（真实日志里 WARNING 多为重试计数，
    #    会淹没处方卡片；WARNING 一律只走 log）
    elif lvl in ("error", "critical", "exception"):
        code = "UNKNOWN_SCREEN"
        for name, c in _EXC_RULES:
            if name in text:
                code = c
                break
        else:
            for pat, c in _TEXT_RULES:
                if pat.search(text):
                    code = c
                    break
        if not _is_noise(text):
            out.append(("error", {
                "code": code, "hint": text[:500], "actions": _ACTIONS.get(code, ["view_screenshot"]),
                "retryable": code in ("NETWORK", "EMULATOR_UNREACHABLE"), "raw": text[:2000],
            }))

    # 4) 其余一律保留为 log（永不丢）
    out.append(("log", {"level": lvl or "info", "text": text[:2000]}))
    return out


# ---- 设备健康信号（真实日志里核实过频率）----
#
# 这些不是"错误"，而是设备层健康指标。来源与实测次数：
#   [Package_name] com.android.launcher3        205 次  -> 游戏退回桌面
#   Game not running                             53 次  -> 同上，更直接
#   Received pure black screenshots ...        45040 次  -> 模拟器息屏/无响应
#   AdbTimeout                                    5 次  -> adb 超时
#
# 只做**识别**，去重与节流在 hook 层（纯函数不该有状态）。
_PKG = re.compile(r"^\[Package_name\]\s+(\S+)")
_GAME_NOT_RUNNING = re.compile(r"Game not running", re.I)
_BLACK_SCREEN = re.compile(r"pure black screenshots|Screenshot is pure black", re.I)
_ADB_TIMEOUT = re.compile(r"AdbTimeout|\badb\b.*timeout", re.I)


def match_device_signal(text: str) -> tuple[str, dict] | None:
    """识别设备健康信号。返回 (kind, data) 或 None。

    kind:
      package        -> {"package": "com.netease.onmyoji"}
      game_stopped   -> {}                     游戏不在了
      black_screen   -> {}                     截图全黑（模拟器息屏）
      adb_timeout    -> {}
    """
    raw = text or ""
    m = _PKG.match(raw.strip())
    if m:
        return "package", {"package": m.group(1)}
    if _BLACK_SCREEN.search(raw):
        return "black_screen", {}
    if _ADB_TIMEOUT.search(raw):
        return "adb_timeout", {}
    if _GAME_NOT_RUNNING.search(raw):
        return "game_stopped", {}
    return None


def is_launcher_package(pkg: str | None) -> bool:
    """桌面/系统包 —— 出现在前台说明游戏没在跑。

    覆盖常见模拟器的 launcher：
      com.android.launcher3 / com.miui.home / com.google.android.apps.nexuslauncher
    """
    p = (pkg or "").lower()
    if not p:
        return False
    return ("launcher" in p) or p.endswith(".home") or "permissioncontroller" in p


# 重试计数 / 状态码噪音：真实日志里这些占了 error 的一半以上
_NOISE = [
    re.compile(r"^第\s*\[?\d+\]?\s*次.*失败"),      # 第[1]次检查寮收获,失败
    re.compile(r"^Error:\s*\d+\s*$"),               # logger.py:0354 的 Error: 0 / 1
    re.compile(r"^第\s*\d+\s*次尝试"),                # 第 N 次尝试
    # 与 "Request human takeover" 同属一次故障的说明文字，不单独成事件
    re.compile(r"^Possible reason #\d+:"),
    # 进程正常退出带出的状态码
    re.compile(r"^Script\b.*process exit"),
]


def _is_noise(text: str) -> bool:
    return any(p.search(text) for p in _NOISE)


def _looks_like_error(text: str) -> bool:
    """文本层面是否像错误。**仅用于 WARNING 及以下的补充判断**，
    ERROR/CRITICAL 级别由调用方直接判定（见 classify）。"""
    if _is_noise(text):
        return False
    low = text.lower()
    if "error" in low or "exception" in low or "traceback" in low:
        return True
    for w in ("失败", "异常", "错误"):
        if w in text and f"无{w}" not in text and f"没有{w}" not in text:
            return True
    return False
