"""通知持久化（契约 §5 `GET /notifications`、`POST /notifications/read`）。

## 为什么需要

前端原本把通知只放在内存里：**刷新页面，未读数和聚合计数全没了**。
「标记已读」也等于白做。

## 设计

通知**不是独立的用户操作对象**，而是从 `error` 事件派生出来的视图：
- 同一（账号, 错误码）在 24h 内聚合成一条，`count` 累加 —— 与前端
  `upsertNotification()` 的规则一致
- `read` 状态是**用户意图**，必须单独持久化，不能从事件推导
- `dismissed` 同理

所以表只存「已读/已忽略」这种用户侧状态，聚合视图每次按需重算。
这样事件流仍然是唯一真相源，不会出现两份数据不一致。
"""
from __future__ import annotations

import json
import os
import re
import sqlite3
import time
from pathlib import Path
import time
from datetime import datetime, timedelta

from engine.store import DB

AGG_WINDOW_HOURS = 24


def ensure_schema():
    con = sqlite3.connect(DB)
    con.execute("""
        CREATE TABLE IF NOT EXISTS notif_state (
            acc    TEXT NOT NULL,
            code   TEXT NOT NULL,
            read   INTEGER NOT NULL DEFAULT 0,
            dismissed INTEGER NOT NULL DEFAULT 0,
            updated_at REAL NOT NULL,
            PRIMARY KEY (acc, code)
        )
    """)
    con.commit()
    con.close()


def _parse_ts(s: str | None) -> datetime | None:
    try:
        return datetime.fromisoformat(str(s).replace("Z", "+00:00"))
    except Exception:
        return None


_KNOWN_CACHE: dict[str, tuple[float, set[str]]] = {}


def _known_accounts() -> set[str]:
    root = os.environ.get("OAS_ROOT")
    if not root:
        return set()
    try:
        cfg = Path(root) / "config"
        key = str(cfg)
        now = time.time()
        cached = _KNOWN_CACHE.get(key)
        if cached and now - cached[0] < 5:
            return cached[1]
        names = {p.stem for p in cfg.glob("*.json")}
        _KNOWN_CACHE[key] = (now, names)
        return names
    except Exception:  # noqa: BLE001
        return set()


def _hint_account(hint: str, fallback: str) -> str:
    """从日志文本推断账号，但只接受真实 config 名。

    1. 行首 [MAVEL] 前缀；
    2. 行内出现已知账号名，例如 "Script MAVEL subprocess terminate failed"；
    3. 都不行才保留 event.acc（调用方标为低置信）。
    Rich 的 [bold]/[red] 不是账号，永远不采信。
    """
    text = str(hint or "").strip()
    known = _known_accounts()
    m = re.match(r"^\[([^\]]+)\]", text)
    if m:
        name = m.group(1)
        if not known or name in known:
            return name
    for name in sorted(known, key=len, reverse=True):
        if not name:
            continue
        if re.search(rf"(?<![A-Za-z0-9_]){re.escape(name)}(?![A-Za-z0-9_])", text):
            return name
    return fallback


def list_notifications(*, hours: int = AGG_WINDOW_HOURS, include_dismissed: bool = False) -> list[dict]:
    """按（账号, 错误码）聚合近 N 小时的错误事件。"""
    ensure_schema()
    since = (datetime.now().astimezone() - timedelta(hours=hours)).isoformat()
    con = sqlite3.connect(DB)
    con.row_factory = sqlite3.Row
    rows = con.execute(
        "SELECT acc, type, payload FROM events WHERE type IN ('error','error.repair') AND ts >= ? ORDER BY seq",
        (since,),
    ).fetchall()
    states = {
        (r["acc"], r["code"]): r
        for r in con.execute("SELECT * FROM notif_state").fetchall()
    }
    con.close()

    agg: dict[tuple[str, str], dict] = {}
    for r in rows:
        evt = json.loads(r["payload"])
        d = evt.get("data") or {}
        code = d.get("code") or "UNKNOWN"
        # OAS server 父进程的 [MAVEL] websocket error 曾被打成当前账号
        # LEVEL；历史事件也按前缀纠正，避免“LEVEL 卡住，正文却是 MAVEL”。
        hint = str(d.get("hint") or "")
        acc = _hint_account(hint, r["acc"])
        d["_acc_effective"] = acc
        key = (acc, code)
        e = agg.get(key)
        if r["type"] == "error.repair":
            if e is not None:
                e["repair"] = {
                    "channel": d.get("channel") or "",
                    "status": d.get("status") or "",
                    "detail": d.get("detail") or "",
                    "at": evt.get("ts"),
                }
            continue
        if e is None:
            agg[key] = {
                "id": f"{acc}:{code}",
                "acc": acc,
                "code": code,
                "hint": d.get("hint") or "",
                "actions": d.get("actions") or [],
                "count": 1,
                "first_at": evt.get("ts"),
                "last_at": evt.get("ts"),
                "has_screenshot": bool(d.get("screen_dir")),
                "fingerprint": d.get("fingerprint") or "",
                "domain": d.get("domain") or "",
                "repeat": d.get("repeat") or 1,
            }
        else:
            e["count"] += 1
            e["last_at"] = evt.get("ts")
            if d.get("hint"):
                e["hint"] = d["hint"]
            if d.get("screen_dir"):
                e["has_screenshot"] = True

    out = []
    for key, e in agg.items():
        st = states.get(key)
        read = bool(st["read"]) if st else False
        dismissed = bool(st["dismissed"]) if st else False
        if dismissed and not include_dismissed:
            continue
        out.append({**e, "read": read, "dismissed": dismissed})

    # 未读优先，然后按最后发生时间倒序
    out.sort(key=lambda x: (x["read"], -(time.mktime(_parse_ts(x["last_at"]).timetuple())
                                        if _parse_ts(x["last_at"]) else 0)))
    return out


def mark_read(ids: list[str] | None = None, *, acc: str | None = None) -> int:
    """ids 形如 `acc:code`。`ids=None` 表示全部已读。"""
    ensure_schema()
    con = sqlite3.connect(DB)
    now = time.time()
    n = 0
    targets = ids
    if targets is None:
        # 全部已读：取当前聚合视图里的所有 id（不含已忽略的）
        targets = [n["id"] for n in list_notifications()]
    for raw in targets:
        if not isinstance(raw, str) or ":" not in raw:
            continue
        a, c = raw.split(":", 1)
        con.execute(
            "INSERT INTO notif_state(acc,code,read,dismissed,updated_at) VALUES(?,?,1,0,?) "
            "ON CONFLICT(acc,code) DO UPDATE SET read=1, updated_at=excluded.updated_at",
            (a, c, now),
        )
        n += 1
    con.commit()
    con.close()
    return n


def dismiss(ids: list[str]) -> int:
    ensure_schema()
    con = sqlite3.connect(DB)
    now = time.time()
    n = 0
    for raw in ids or []:
        if not isinstance(raw, str) or ":" not in raw:
            continue
        a, c = raw.split(":", 1)
        con.execute(
            "INSERT INTO notif_state(acc,code,read,dismissed,updated_at) VALUES(?,?,1,1,?) "
            "ON CONFLICT(acc,code) DO UPDATE SET read=1, dismissed=1, updated_at=excluded.updated_at",
            (a, c, now),
        )
        n += 1
    con.commit()
    con.close()
    return n


def unread_count() -> int:
    return sum(1 for n in list_notifications() if not n["read"])
