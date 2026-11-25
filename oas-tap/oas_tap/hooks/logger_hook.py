"""patch logging.Logger._log —— 唯一拦截点。

注：不用 handler，因为 OAS 的 set_file_logger() 会重置 logger.handlers
（`logger.handlers = [h for h in logger.handlers if not isinstance(h, (FileHandler, RichFileHandler))]`），
任何后加的 handler 都可能被它清掉；压到 Logger._log 层则不受影响。
"""
from __future__ import annotations

import logging
import threading

import re

from ..emitter import get_emitter
from ..parsers.logs import classify
from ..parsers.steps import StepTracker

# `<<< UI GOTO PAGE_MAIN >>>` 出现在 classify 输出的 log.text 里（rich 标签已剥）
_HR3 = re.compile(r"^<<<\s*(.+?)\s*>>>$")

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


_state = {"task": None, "failed": False}
_steps = StepTracker()


def _patched(self, level, msg, args, exc_info=None, extra=None, stack_info=False, stacklevel=1):
    try:
        if level >= logging.INFO:
            text = _format(msg, args)
            em = get_emitter()
            if em.enabled and text:
                for type_, data in classify(logging.getLevelName(level), text):
                    # 跟踪当前任务成败，修正 task.finished 的 result
                    if type_ == "task.started":
                        _state["task"] = data.get("task")
                        _state["failed"] = False
                        _steps.reset(data.get("task"))
                    elif type_ == "log":
                        # 任务进行中的 `<<< TITLE >>>` 聚合成 task.step。
                        # 注意：要用**原始文本**判断（classify 已剥掉 rich 标签和尖括号）
                        if _state["task"]:
                            step = _steps.feed_raw(text)
                            if step:
                                em.emit("task.step", step)
                    elif type_ == "error":
                        _state["failed"] = True
                    elif type_ == "task.finished":
                        # OAS 的 "Scheduler: End task" 无论成败都会打，
                        # 因此结果要靠期间是否出现过 error 判定
                        data = {**data,
                                "result": "fail" if _state["failed"] else "ok",
                                "duration_s": None}
                        # 任务结束前把挂起的最后一个 step 强制冲出去（无视节流）
                        final = _steps.tick(force=True)
                        if final:
                            em.emit("task.step", final)
                        _state["task"] = None
                        _state["failed"] = False
                    em.emit(type_, data)
                # 到点补发被节流的 step（保证中间状态不丢）
                if _state["task"]:
                    pend = _steps.tick()
                    if pend:
                        em.emit("task.step", pend)
    except Exception:
        pass  # 埋点绝不影响引擎
    return _orig_log(self, level, msg, args, exc_info=exc_info, extra=extra,
                     stack_info=stack_info, stacklevel=stacklevel)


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
