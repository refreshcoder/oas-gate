"""错误分级：先区分游戏客户端问题与 OAS 自身问题。

原则：
- 游戏客户端/设备问题 → ADB 层面处理，不重启 OAS 配置；
- OAS 自身的配置/进程/路由问题 → 只重启该账号的 OAS 脚本；
- 网络/活动/资源类问题不盲目重启；
- 同一错误指纹优先自动修复，重复失败再通知/AI。
"""
from __future__ import annotations

import re

# 明确属于游戏客户端/设备侧的错误码
GAME_CODES = {"GAME_CRASHED", "EMULATOR_UNREACHABLE"}
# 明确属于 OAS 自身配置/进程侧的错误码
OAS_CODES = {"CONFIG_INVALID", "HUMAN_TAKEOVER"}

_GAME_HINTS = (
    "gamestuck", "game stuck", "game crashed", "game page unknown",
    "game too many click", "adberror", "adb timeout", "adb command",
    "image truncated", "device not found", "client window not found",
    "game not running", "black screen", "game died",
)
_OAS_HINTS = (
    "notifier", "nosuchnotifier", "config invalid", "attributeerror",
    "typeerror", "keyerror", "indexerror", "valueerror",
    "task `", "request human takeover", "run script", "script process",
)


def classify(code: str | None, hint: str | None) -> str:
    """返回 game / oas / network / resource / unknown。"""
    c = (code or "").upper()
    h = (hint or "").lower()
    if c in GAME_CODES:
        return "game"
    if c in OAS_CODES:
        return "oas"
    if c == "NETWORK" or any(x in h for x in ("readtimeout", "connection", "timed out", "timeout")):
        return "network"
    if c in ("RESOURCE_EMPTY", "ACTIVITY_ENDED"):
        return "resource"
    if any(x in h for x in _GAME_HINTS):
        return "game"
    if any(x in h for x in _OAS_HINTS):
        return "oas"
    return "unknown"


def fingerprint(code: str | None, hint: str | None) -> str:
    """把同一原因的报错归一化，用于“上一次错误”去重。"""
    c = (code or "UNKNOWN").upper()
    text = (hint or "").lower()
    text = re.sub(r"https?://[^\s)]+", "URL", text)
    text = re.sub(r"\b\d{1,5}\b", "N", text)
    text = re.sub(r"\s+", " ", text).strip()
    return f"{c}:{text[:180]}"


def repair_channel(domain: str) -> str | None:
    """可自动修复时的首选渠道。"""
    if domain == "game":
        return "adb_restart_game"
    if domain == "oas":
        return "oas_restart"
    return None
