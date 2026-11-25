"""历史统计：从 events 表聚合 runs / 成功率 / 耗时。

数据来源是真实事件（`task.started` + `task.finished`），不是 mock。

契约 `GET /accounts/{id}/runs?from=&to=&result=` 的落地。
"""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timedelta

from engine.store import DB


def _ts(evt: dict) -> datetime | None:
    try:
        return datetime.fromisoformat(str(evt.get("ts")).replace("Z", "+00:00"))
    except Exception:
        return None


def list_runs(acc: str, *, since: datetime | None = None,
              result: str | None = None, limit: int = 200) -> list[dict]:
    """把 task.started / task.finished 配对成一次"运行记录"。"""
    con = sqlite3.connect(DB)
    con.row_factory = sqlite3.Row
    rows = con.execute(
        "SELECT seq, payload FROM events WHERE acc=? AND type IN "
        "('task.started','task.finished') ORDER BY seq", (acc,)
    ).fetchall()
    con.close()

    open_task: dict | None = None
    out: list[dict] = []
    for r in rows:
        evt = json.loads(r["payload"])
        d = evt.get("data") or {}
        t = _ts(evt)
        if evt["type"] == "task.started":
            open_task = {"task": d.get("task"), "start": t, "seq0": r["seq"]}
        elif evt["type"] == "task.finished":
            started = open_task or {}
            # 任务名以 finished 为准（started 可能属于上一个未闭合的任务）
            dur = None
            if started.get("start") and t:
                dsec = (t - started["start"]).total_seconds()
                if 0 <= dsec < 86400:
                    dur = int(dsec)
            res = d.get("result") or ("ok" if d.get("duration_s") else "ok")
            out.append({
                "task": d.get("task") or started.get("task"),
                "result": res,
                "duration_s": d.get("duration_s") or dur,
                "at": evt.get("ts"),
                "why": d.get("why"),
            })
            open_task = None

    if since is not None:
        out = [x for x in out if x["at"] and _ts({"ts": x["at"]}) and _ts({"ts": x["at"]}) >= since]
    if result:
        out = [x for x in out if x["result"] == result]
    return out[-limit:][::-1]


def daily_stats(acc: str, days: int = 7) -> dict:
    """近 N 天按任务的成败与平均耗时。"""
    since = datetime.now().astimezone() - timedelta(days=days)
    runs = list_runs(acc, since=since, limit=5000)

    by_task: dict[str, dict] = {}
    by_day: dict[str, dict] = {}
    for r in runs:
        name = r["task"] or "—"
        e = by_task.setdefault(name, {"task": name, "ok": 0, "fail": 0, "skip": 0,
                                      "abort": 0, "dur_sum": 0, "dur_n": 0})
        if r["result"] in ("ok", "fail", "skip", "abort"):
            e[r["result"]] += 1
        if r["duration_s"]:
            e["dur_sum"] += r["duration_s"]
            e["dur_n"] += 1

        day = (r["at"] or "")[:10]
        dstat = by_day.setdefault(day, {"date": day, "total": 0, "ok": 0, "fail": 0})
        dstat["total"] += 1
        if r["result"] == "ok":
            dstat["ok"] += 1
        elif r["result"] == "fail":
            dstat["fail"] += 1

    tasks = []
    for e in by_task.values():
        n = e["ok"] + e["fail"] + e["skip"] + e["abort"]
        tasks.append({
            "task": e["task"], "ok": e["ok"], "fail": e["fail"],
            "skip": e["skip"], "abort": e["abort"],
            "total": n,
            "success_rate": round(e["ok"] / n, 3) if n else 0.0,
            "avg_duration_s": int(e["dur_sum"] / e["dur_n"]) if e["dur_n"] else None,
        })
    tasks.sort(key=lambda x: (-x["total"], x["task"]))

    days_list = sorted(by_day.values(), key=lambda x: x["date"])
    return {"days": days, "tasks": tasks, "by_day": days_list,
            "total_runs": len(runs)}
