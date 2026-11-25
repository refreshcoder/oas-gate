"""hook `multiprocessing.Queue.put` —— 截获 OAS 推给界面的结构化调度数据。

证据（`vendor/oas/script.py:332`）：

    if self.state_queue:
        self.state_queue.put({"schedule": self.config.get_schedule_data()})

`get_schedule_data()`（`module/config/config.py:244`）返回：

    {
      "running": {"name": "Orochi", "next_run": "2026-11-25 13:00:00"} | {},
      "pending": [{"name": ..., "next_run": ...}, ...],
      "waiting": [{"name": ..., "next_run": ...}, ...],
    }

这正是契约 `schedule.changed` 的 `data` 结构（event-contract.md §2）。
**不需要改 OAS 一行**：hook 队列的 put 即可，且因 state_queue 为 None 时
OAS 根本不调用，hook 也自然不产生噪音。
"""
from __future__ import annotations

import multiprocessing
import multiprocessing.queues   # 显式导入子模块：sitecustomize 阶段它可能尚未被加载
import threading
import time

from ..emitter import get_emitter

_installed = False
_lock = threading.Lock()
_orig_put = multiprocessing.queues.Queue.put

# 去重：调度数据只在真正变化时上报，避免每次 get_next_task 都刷一条
_last: dict = {"fp": None, "ts": 0.0}
_MIN_INTERVAL = 1.0     # 秒；同一内容至少间隔这么久才重复上报


def _fingerprint(sched: dict) -> str:
    """结构指纹，用于判断调度是否真的变了。"""
    running = sched.get("running") or {}
    parts = [f"R:{running.get('name')}@{running.get('next_run')}"]
    for key in ("pending", "waiting"):
        items = sched.get(key) or []
        parts.append(key + ":" + "|".join(f"{i.get('name')}@{i.get('next_run')}" for i in items))
    return "#".join(parts)


def _patched_put(self, obj, block=True, timeout=None):
    try:
        if isinstance(obj, dict) and "schedule" in obj:
            _emit_schedule(obj["schedule"])
    except Exception:
        pass  # 埋点绝不影响引擎
    return _orig_put(self, obj, block=block, timeout=timeout)


def _emit_schedule(sched: dict):
    if not isinstance(sched, dict):
        return
    fp = _fingerprint(sched)
    now = time.monotonic()
    if fp == _last["fp"] and (now - _last["ts"]) < _MIN_INTERVAL:
        return
    _last["fp"] = fp
    _last["ts"] = now

    em = get_emitter()
    if not em.enabled:
        return
    # 只保留契约里定义的三个字段，去掉内部多余内容
    data = {
        "running": sched.get("running") or {},
        "pending": sched.get("pending") or [],
        "waiting": sched.get("waiting") or [],
    }
    em.emit("schedule.changed", data)


def install() -> bool:
    global _installed
    with _lock:
        if _installed:
            return True
        multiprocessing.queues.Queue.put = _patched_put
        _installed = True
        return True


def uninstall():
    global _installed
    with _lock:
        multiprocessing.queues.Queue.put = _orig_put
        _installed = False
