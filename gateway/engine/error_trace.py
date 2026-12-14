"""错误处理追溯：从持久化事件里还原每次故障的完整时间线。

不新增第二份状态——事件本身已经落 SQLite；这里只做按 fingerprint 聚合，
让「当时报了什么、哪个渠道处理、AI 做了什么、最后好了没有」可以回看。
"""
from __future__ import annotations

import json
import sqlite3
from typing import Any

from engine.ai_redact import redact
from engine.issue_text import title as issue_title
from engine.store import DB

TYPES = ("error", "error.repair", "error.handling", "ai.decision",
         "ai.executed", "ai.skipped")


def _rows(acc: str, limit: int = 4000) -> list[dict]:
    con = sqlite3.connect(DB, timeout=5)
    con.row_factory = sqlite3.Row
    try:
        rows = con.execute(
            "SELECT seq,ts,type,payload FROM events WHERE acc=? AND type IN ("
            + ",".join("?" * len(TYPES)) + ") ORDER BY seq DESC LIMIT ?",
            (acc, *TYPES, max(1, min(10000, int(limit)))),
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
        out.append({"at": e["ts"], "type": t, "label": label, "detail": detail})
    return out


def list_errors(acc: str, limit: int = 50) -> list[dict]:
    groups: dict[str, list[dict]] = {}
    for e in _rows(acc):
        d = e["data"]
        key = str(d.get("fingerprint") or d.get("code") or "unknown")
        groups.setdefault(key, []).append(e)

    items = []
    for key, events in groups.items():
        errors = [e for e in events if e["type"] == "error"]
        if not errors:
            continue
        first = errors[0]; last = errors[-1]
        d0 = first["data"]; dl = last["data"]
        status, active = _status(events)
        screen = next((e["data"].get("screen_dir") for e in reversed(events)
                       if e["data"].get("screen_dir")), None)
        channel = next((e["data"].get("channel") for e in reversed(events)
                        if e["type"] == "error.repair" and e["data"].get("channel")), "")
        ai_action = next((e["data"].get("action") for e in reversed(events)
                          if e["type"] in ("ai.decision", "ai.executed")
                          and e["data"].get("action")), "")
        items.append({
            "key": key,
            "acc": acc,
            "code": d0.get("code") or "UNKNOWN",
            "title": issue_title(str(d0.get("code") or "UNKNOWN")),
            "hint": redact(str(d0.get("hint") or ""))[:500],
            "status": status,
            "active": active,
            "repeat": int(dl.get("repeat") or len(errors)),
            "first_at": first["ts"],
            "last_at": last["ts"],
            "channel": channel,
            "ai_action": ai_action,
            "has_screenshot": bool(screen),
            "screen_dir": screen,
            "timeline": _timeline(events)[-200:],
        })
    items.sort(key=lambda x: str(x.get("last_at") or ""), reverse=True)
    return items[:max(1, min(200, int(limit)))]


def get_error(acc: str, key: str) -> dict | None:
    return next((x for x in list_errors(acc, limit=200) if x["key"] == key), None)
