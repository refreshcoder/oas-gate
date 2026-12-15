"""错误处理追溯：从持久化事件里还原每次故障的完整时间线。

不新增第二份状态——事件本身已经落 SQLite；这里只做按 fingerprint 聚合，
让「当时报了什么、哪个渠道处理、AI 做了什么、最后好了没有」可以回看。
"""
from __future__ import annotations

import json
import re
import sqlite3
from typing import Any

from engine.ai_redact import redact
from engine.issue_text import title as issue_title
from engine.store import DB

TYPES = ("error", "error.repair", "error.handling", "ai.decision",
         "ai.executed", "ai.skipped", "state.changed", "task.started", "task.finished")
# 同一 fingerprint 的连续报错算一次故障；隔了这么久再报算新 episode。
EPISODE_GAP_S = 10 * 60
GLOBAL_ACC = "__oas__"


def _rows(limit: int = 8000) -> list[dict]:
    con = sqlite3.connect(DB, timeout=5)
    con.row_factory = sqlite3.Row
    try:
        rows = con.execute(
            "SELECT seq,ts,type,payload FROM events WHERE type IN ("
            + ",".join("?" * len(TYPES)) + ") ORDER BY rowid DESC LIMIT ?",
            (*TYPES, max(1, min(20000, int(limit)))),
        ).fetchall()
    finally:
        con.close()
    out = []
    for r in reversed(rows):
        try:
            ev = json.loads(r["payload"])
        except Exception:  # noqa: BLE001
            continue
        out.append({"seq": r["seq"], "ts": r["ts"], "type": r["type"],
                    "acc": ev.get("acc") or "unknown",
                    "origin": ev.get("origin") or "legacy",
                    "account_source": ev.get("account_source") or "legacy",
                    "data": ev.get("data") or {}})
    return out


def _status(events: list[dict]) -> tuple[str, bool]:
    status = "open"
    active = False
    for e in events:
        d = e["data"]; t = e["type"]
        if t == "error.handling":
            status = str(d.get("stage") or "handling")
            active = bool(d.get("active"))
        elif t == "error.repair":
            st = str(d.get("status") or "")
            if st:
                status = st
                active = st in ("repairing", "verifying")
        elif t == "ai.decision":
            status = "ai_deciding"; active = True
        elif t == "ai.skipped":
            status = "ai_skipped"; active = False
        elif t == "ai.executed":
            status = "ai_done"; active = False
        elif t == "state.changed":
            if str(d.get("to") or "") == "RUNNING":
                status = "recovered"; active = False
        elif t == "task.started":
            status = "recovered"; active = False
        elif t == "error":
            status = "open"; active = False
    return status, active


def _timeline(events: list[dict]) -> list[dict]:
    out = []
    for e in events:
        d = e["data"]; t = e["type"]
        label = {
            "error": "引擎报错",
            "error.repair": "自动修复",
            "error.handling": "处理进度",
            "ai.decision": "AI 判定",
            "ai.executed": "AI 执行",
            "ai.skipped": "AI 跳过",
        }.get(t, t)
        detail = ""
        if t == "error":
            detail = redact(str(d.get("hint") or ""))[:500]
        elif t == "error.repair":
            detail = f"{d.get('channel') or '—'} · {d.get('status') or '—'} · {d.get('detail') or ''}"[:500]
        elif t == "error.handling":
            detail = f"{d.get('stage') or '—'} {d.get('progress') or 0:.0%} · {d.get('detail') or ''}"[:500]
        elif t == "ai.decision":
            detail = f"{d.get('action') or '无动作'} · {d.get('confidence') or 0:.0%} · {d.get('reason') or d.get('error') or ''}"[:500]
        elif t == "ai.executed":
            detail = f"{d.get('action') or ''} · {d.get('result') or ''}"[:500]
        elif t == "ai.skipped":
            detail = str(d.get("reason") or "")[:500]
        elif t == "state.changed":
            detail = f"{d.get('from') or '—'} → {d.get('to') or '—'} · {d.get('reason') or ''}"[:500]
        elif t == "task.started":
            detail = f"开始 {d.get('task') or ''}"[:500]
        elif t == "task.finished":
            detail = f"结束 {d.get('task') or ''} · {d.get('result') or ''}"[:500]
        out.append({"at": e["ts"], "type": t, "label": label, "detail": detail})
    return out


def _episodes(events: list[dict]) -> list[list[dict]]:
    """把同一 fingerprint 的连续报错切成一次故障。

    旧实现按 fingerprint 永久聚合，一条“卡未知界面”会从 12-01 一直
    连到 12-14，最近一次截图和修复记录都看不出来。
    """
    out: list[list[dict]] = []
    cur: list[dict] = []
    last_error_at = None
    for e in events:
        if e["type"] == "error":
            if cur and last_error_at and _ts_gap(e["ts"], last_error_at) > EPISODE_GAP_S:
                out.append(cur); cur = []
            last_error_at = e["ts"]
        if cur or e["type"] == "error":
            cur.append(e)
    if cur:
        out.append(cur)
    return [x for x in out if any(e["type"] == "error" for e in x)]


def _ts_gap(a: str, b: str) -> float:
    from datetime import datetime
    try:
        return abs((datetime.fromisoformat(a) - datetime.fromisoformat(b)).total_seconds())
    except Exception:  # noqa: BLE001
        return 0.0


def list_errors(acc: str, limit: int = 50) -> list[dict]:
    by_key: dict[tuple[str, str], list[dict]] = {}
    for e in _rows():
        origin = e.get("origin") or "legacy"
        if acc == GLOBAL_ACC:
            # 父进程没有账号身份：只进全局流。历史事件没有 origin，也放这里，
            # 不再根据 [MAVEL] / 正文 / argv 猜配置。
            if origin not in ("global", "legacy"):
                continue
            eff = GLOBAL_ACC
        else:
            # 账号错误只信 process 来源；request 为 Phase 4 预留。
            if origin != "process" or e.get("acc") != acc:
                continue
            eff = acc
        d = e["data"]
        fp = str(d.get("fingerprint") or d.get("code") or "unknown")
        by_key.setdefault((eff, fp), []).append(e)

    items = []
    for (eff, fp), events in by_key.items():
        for episode in _episodes(events):
            errors = [e for e in episode if e["type"] == "error"]
            if not errors:
                continue
            first, last = errors[0], errors[-1]
            status, active = _status(episode)
            screen = next((e["data"].get("screen_dir") for e in reversed(episode)
                           if e["data"].get("screen_dir")), None)
            channel = next((e["data"].get("channel") for e in reversed(episode)
                            if e["type"] == "error.repair" and e["data"].get("channel")), "")
            ai_action = next((e["data"].get("action") for e in reversed(episode)
                              if e["type"] in ("ai.decision", "ai.executed")
                              and e["data"].get("action")), "")
            hint = str(last["data"].get("hint") or first["data"].get("hint") or "")
            items.append({
                "key": f"{eff}:{fp}@{first['ts']}",
                "acc": eff,
                "code": first["data"].get("code") or "UNKNOWN",
                "title": issue_title(str(first["data"].get("code") or "UNKNOWN")),
                "hint": redact(hint)[:500],
                "status": status,
                "active": active,
                "repeat": len(errors),
                "first_at": first["ts"],
                "last_at": episode[-1]["ts"],
                "channel": channel,
                "ai_action": ai_action,
                "source": "global" if eff == GLOBAL_ACC else "process",
                "has_screenshot": bool(screen),
                "screen_dir": screen,
                "timeline": _timeline(episode)[-200:],
            })
    items.sort(key=lambda x: str(x.get("last_at") or ""), reverse=True)
    return items[:max(1, min(200, int(limit)))]

def get_error(acc: str, key: str) -> dict | None:
    return next((x for x in list_errors(acc, limit=200) if x["key"] == key), None)
