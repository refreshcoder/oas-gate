"""patch logging.Logger._log —— 唯一拦截点。

注：不用 handler，因为 OAS 的 set_file_logger() 会重置 logger.handlers
（`logger.handlers = [h for h in logger.handlers if not isinstance(h, (FileHandler, RichFileHandler))]`），
任何后加的 handler 都可能被它清掉；压到 Logger._log 层则不受影响。
"""
from __future__ import annotations

import logging
from pathlib import Path
import threading
import time

import re

from ..emitter import get_emitter
from ..parsers.logs import (classify, match_screen_dir, is_screen_dir_marker,
                             match_device_signal, is_launcher_package)
from ..parsers.steps import StepTracker

# `<<< UI GOTO PAGE_MAIN >>>` 出现在 classify 输出的 log.text 里（rich 标签已剥）
_HR3 = re.compile(r"^<<<\s*(.+?)\s*>>>$")
# OAS server 父进程日志常带 [MAVEL]/[LEVEL] 前缀；不能把 MAVEL 的
# websocket 错误记到 LEVEL 名下。
_ACC_PREFIX = re.compile(r"^\[([^\]]+)\]")
_ACC_CACHE = {"at": 0.0, "root": "", "names": set()}


def _known_account(name: str, em) -> str | None:
    """只有 config/<name>.json 存在时，[name] 才当账号前缀。

    Rich 日志里大量 [bold]/[red]/[INFO] 样式标签，不能把它们
    当成账号，否则会凭空出现 bold 这种“配置”。
    """
    if not name or "/" in name or "\\" in name:
        return None
    try:
        root = Path(em.log_dir).resolve().parent
        now = time.monotonic()
        if _ACC_CACHE["root"] != str(root) or now - _ACC_CACHE["at"] > 5:
            names = {p.stem for p in (root / "config").glob("*.json")}
            _ACC_CACHE.update(at=now, root=str(root), names=names)
        return name if name in _ACC_CACHE["names"] else None
    except Exception:
        return None

_installed = False
_lock = threading.Lock()
_orig_log = logging.Logger._log


def _format(msg, args) -> str:
    try:
        if args:
            return msg % args if isinstance(msg, str) else str(msg)
        return str(msg)
    except Exception:
        # rich/自定义对象的 __str__ 可能炸，绝不外抛
        try:
            return str(msg)
        except Exception:
            return "<unprintable>"


# 设备信号节流：黑屏告警在故障时能 5 秒刷 20 多条，必须限流，
# 否则一次息屏就能把事件流灌满。
DEV_WARN_MIN_INTERVAL = 60.0
_dev = {"last_pkg": None, "last_black": 0.0, "last_adb": 0.0,
        # 累计计数交给 gateway 判断"最近 N 分钟有没有异常"，
        # tap 只报"又发生了一次"，不自己算窗口。
        }

_state = {"task": None, "failed": False,
          # OAS 的错误截图目录。日志里先出现「保存详细错误...」标记行，
          # **下一行**才是路径，所以要留一个 pending 位。
          "screen_dir": None, "expect_screen_dir": False}
_steps = StepTracker()


def _patched(self, level, msg, args, exc_info=None, extra=None, stack_info=False, stacklevel=1):
    try:
        if level >= logging.INFO:
            text = _format(msg, args)
            em = get_emitter()
            if em.enabled and text:
                m_acc = _ACC_PREFIX.match(text)
                account = _known_account(m_acc.group(1), em) if m_acc else None
                # 设备健康信号（包名变化/黑屏/adb 超时）：先于 classify 处理，
                # 且**不影响**该行继续作为 log 保留
                _catch_device(text)
                # 截图路径是独立的两行（标记行 + 路径行），先于 classify 处理
                _catch_screen_dir(text)
                for type_, data in classify(logging.getLevelName(level), text):
                    # 跟踪当前任务成败，修正 task.finished 的 result
                    if type_ == "task.started":
                        _state["task"] = data.get("task")
                        _state["failed"] = False
                        _state["screen_dir"] = None
                        _state["expect_screen_dir"] = False
                        _steps.reset(data.get("task"))
                    elif type_ == "log":
                        # 给 log 事件补上当前任务名：前端「按任务分组」视图依赖它，
                        # 否则所有日志都归到「系统」组，分组就没意义了。
                        if _state["task"]:
                            data = {**data, "task": _state["task"]}
                        # 任务进行中的 `<<< TITLE >>>` 聚合成 task.step。
                        # 注意：要用**原始文本**判断（classify 已剥掉 rich 标签和尖括号）
                        if _state["task"]:
                            step = _steps.feed_raw(text)
                            if step:
                                em.emit("task.step", step, account=account, account_source="prefix" if account else None)
                    elif type_ == "error":
                        _state["failed"] = True
                        if _state["screen_dir"]:
                            data = {**data, "screen_dir": _state["screen_dir"]}
                    elif type_ == "task.finished":
                        # OAS 的 "Scheduler: End task" 无论成败都会打，
                        # 因此结果要靠期间是否出现过 error 判定
                        data = {**data,
                                "result": "fail" if _state["failed"] else "ok",
                                "duration_s": None}
                        # 任务结束前把挂起的最后一个 step 强制冲出去（无视节流）
                        final = _steps.tick(force=True)
                        if final:
                            em.emit("task.step", final, account=account, account_source="prefix" if account else None)
                        _state["task"] = None
                        _state["failed"] = False
                    em.emit(type_, data, account=account,
                            account_source="prefix" if account else None)
                # 到点补发被节流的 step（保证中间状态不丢）
                if _state["task"]:
                    pend = _steps.tick()
                    if pend:
                        em.emit("task.step", pend, account=account, account_source="prefix" if account else None)
    except Exception:
        pass  # 埋点绝不影响引擎
    return _orig_log(self, level, msg, args, exc_info=exc_info, extra=extra,
                     stack_info=stack_info, stacklevel=stacklevel)


def _catch_device(text: str):
    """识别设备健康信号并按需发 device.state 事件（带节流）。

    包名只在**变化时**发（每次都发会产生噪音）；
    黑屏/adb 超时按 DEV_WARN_MIN_INTERVAL 节流。
    """
    sig = match_device_signal(text)
    if not sig:
        return
    kind, data = sig

    if kind == "package":
        pkg = data.get("package")
        if pkg == _dev["last_pkg"]:
            return
        _dev["last_pkg"] = pkg
        payload = {"kind": "package", "package": pkg,
                   "game_running": not is_launcher_package(pkg)}
    elif kind == "game_stopped":
        # 明确停止：即使包名没变也要报
        payload = {"kind": "game_stopped", "game_running": False}
    elif kind in ("black_screen", "adb_timeout"):
        now = time.monotonic()
        key = "last_black" if kind == "black_screen" else "last_adb"
        if now - _dev[key] < DEV_WARN_MIN_INTERVAL:
            return
        _dev[key] = now
        payload = {"kind": kind}
    else:
        return

    em = get_emitter()
    if not em.enabled:
        return
    em.emit("device.state", payload)


def _catch_screen_dir(text: str):
    """捕获 OAS 打印的错误截图目录（标记行 + 下一行路径）。"""
    if is_screen_dir_marker(text):
        _state["expect_screen_dir"] = True
        return
    if _state["expect_screen_dir"]:
        p = match_screen_dir(text)
        if p:
            _state["screen_dir"] = p
        _state["expect_screen_dir"] = False


def install() -> bool:
    global _installed
    with _lock:
        if _installed:
            return True
        logging.Logger._log = _patched
        _installed = True
        return True


def uninstall():
    global _installed
    with _lock:
        logging.Logger._log = _orig_log
        _installed = False
