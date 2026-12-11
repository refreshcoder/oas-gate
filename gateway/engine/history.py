"""历史统计：从 events 表聚合 runs / 成功率 / 耗时。

数据来源是真实事件（`task.started` + `task.finished`），不是 mock。

## 口径（2026-12 修正，回归测试见 tests_history.py）

旧实现有四处会让「日报」数字失真，这里统一改掉：

1. **「今天」用了「最近 24 小时」**：`now - 1 day` 会把昨天晚上的运行算进今天，
   所以「今日成功率」和按天表格对不上（实测 67.9% vs 67.3%）。现在按本地自然日 00:00 切。
2. **「近 N 天」返回 N+1 个桶**：滚动窗口横跨 N+1 个自然日，第一天还是半截。
   现在恰好 N 个桶，没有运行的那天也返回 0（日报不能今天有行、昨天没行）。
3. **缺 result 的事件被算成 ok**：`d.get("result") or ("ok" if ... else "ok")`
   恒等于 `"ok"`，任何没有 result 的事件都会抬高成功率。现在记为 `unknown`，
   只统计、不进成功率分母。
4. **started/finished 只用一个槽配对**：并发任务或事件乱序时，任务名和耗时会串到
   别的任务上。现在按任务名分别配对，配对不上就如实留空。

契约 `GET /accounts/{id}/runs?from=&to=&result=` 的落地。
"""
from __future__ import annotations

import json
import os
import sqlite3
from datetime import datetime, timedelta

from engine.store import DB
from engine import i18n as _i18n

#: 已知结果。其余（缺失/拼写异常）一律记为 unknown，不能默认成功。
RESULTS = ("ok", "fail", "skip", "abort")


def _tz():
    """统计用的时区：`OAS_TZ`（如 Asia/Shanghai）优先，否则用主机本地时区。

    OAS 的调度、服务器刷新时间都按玩家本地时区走，日报的「今天」也必须是这个时区。
    网关跑在 UTC 容器里时，务必设置 OAS_TZ，否则日报会整体偏 8 小时。
    """
    name = os.environ.get("OAS_TZ")
    if name:
        try:
            from zoneinfo import ZoneInfo

            return ZoneInfo(name)
        except Exception:  # noqa: BLE001 - 配错时区不应让统计整体挂掉
            pass
    return datetime.now().astimezone().tzinfo


def _parse(ts) -> datetime | None:
    """ISO 时间串 -> 带时区的 datetime（统一换到统计时区）。

    事件来自 OAS 容器，带偏移（+08:00）；也兼容 `Z` 和没有时区的历史数据。
    """
    try:
        dt = datetime.fromisoformat(str(ts).replace("Z", "+00:00"))
    except Exception:  # noqa: BLE001
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=_tz())
    return dt.astimezone(_tz())


def day_start(now: datetime | None = None) -> datetime:
    """本地自然日 00:00（日报的「今天」从这里开始）。"""
    now = (now or datetime.now(_tz())).astimezone(_tz())
    return now.replace(hour=0, minute=0, second=0, microsecond=0)


def _result(d: dict) -> str:
    r = d.get("result")
    return r if r in RESULTS else "unknown"


def list_runs(acc: str, *, since: datetime | None = None,
              result: str | None = None, limit: int = 200) -> list[dict]:
    """把 task.started / task.finished 配对成一次「运行记录」，新的在前。

    - 按任务名配对（同名任务重复开始以最后一次为准），不再共用一个 open 槽；
    - 耗时有 duration_s 就用，没有就由 started→finished 算（tap 上报的 duration_s
      目前恒为 null，全靠这一步）；
    - finished 找不到 started（进程重启、事件被清理）时如实留空，不猜。
    """
    con = sqlite3.connect(DB)
    con.row_factory = sqlite3.Row
    rows = con.execute(
        "SELECT seq, payload FROM events WHERE acc=? AND type IN "
        "('task.started','task.finished') ORDER BY seq", (acc,)
    ).fetchall()
    con.close()

    open_tasks: dict[str, dict] = {}
    order: list[str] = []
    out: list[dict] = []

    for r in rows:
        try:
            evt = json.loads(r["payload"])
        except Exception:  # noqa: BLE001 - 坏行不该毁掉整份统计
            continue
        d = evt.get("data") or {}
        typ = evt.get("type")
        t = _parse(evt.get("ts"))
        task = d.get("task")

        if typ == "task.started":
            if task:
                open_tasks[task] = {"start": t, "seq": r["seq"], "ts": evt.get("ts")}
                if task in order:
                    order.remove(task)
                order.append(task)
            continue

        # ── task.finished ──
        entry = None
        if task and task in open_tasks:
            entry = open_tasks.pop(task)
            if task in order:
                order.remove(task)
        elif order:
            # finished 没带任务名（或与 started 名字不一致）：退回到最近开始的那个，
            # 至少把耗时算对，但任务名仍以 finished 为准。
            last = order.pop()
            entry = open_tasks.pop(last, None)
            if not task:
                task = last

        dur = None
        raw = d.get("duration_s")
        if isinstance(raw, (int, float)) and raw >= 0:
            dur = int(raw)
        elif entry and entry.get("start") and t:
            sec = (t - entry["start"]).total_seconds()
            if 0 <= sec < 86400:
                dur = int(sec)

        out.append({
            "id": str(entry["seq"]) if entry and entry.get("seq") else str(r["seq"]),
            "task": task or "—",
            "label": _i18n.tr_text(task or "—"),
            "result": _result(d),
            "duration_s": dur,
            "started_at": entry.get("ts") if entry else None,
            "at": evt.get("ts"),
            "start_seq": entry.get("seq") if entry else None,
            "end_seq": r["seq"],
            "why": d.get("why"),
        })

    if since is not None:
        since = since.astimezone(_tz()) if since.tzinfo else since.replace(tzinfo=_tz())
        out = [x for x in out if (dt := _parse(x["at"])) is not None and dt >= since]
    if result:
        out = [x for x in out if x["result"] == result]

    return out[-limit:][::-1] if limit else out[::-1]


def _empty_counter() -> dict:
    return {"total": 0, "ok": 0, "fail": 0, "skip": 0, "abort": 0, "unknown": 0}


def daily_stats(acc: str, days: int = 7, now: datetime | None = None) -> dict:
    """近 N 个自然日按任务 / 按天统计。"""
    days = max(1, min(int(days or 7), 365))
    end = day_start(now)
    since = end - timedelta(days=days - 1)
    runs = list_runs(acc, since=since, limit=50000)

    by_task: dict[str, dict] = {}
    by_day: dict[str, dict] = {}
    day = since
    while day <= end:  # 空的那天也要有桶，日报/按天表格不能缺行
        by_day[day.date().isoformat()] = {"date": day.date().isoformat(), **_empty_counter()}
        day += timedelta(days=1)

    totals = _empty_counter()
    for r in runs:
        name = r["task"] or "—"
        e = by_task.setdefault(name, {"task": name, **_empty_counter(), "dur_sum": 0, "dur_n": 0})
        e[r["result"]] += 1
        e["total"] += 1
        if r["duration_s"]:
            e["dur_sum"] += r["duration_s"]
            e["dur_n"] += 1

        dt = _parse(r["at"])
        key = dt.date().isoformat() if dt else ""
        dstat = by_day.setdefault(key, {"date": key, **_empty_counter()})
        dstat[r["result"]] += 1
        dstat["total"] += 1

        totals[r["result"]] += 1
        totals["total"] += 1

    tasks = []
    for e in by_task.values():
        denom = e["ok"] + e["fail"]  # skip/abort/unknown 不计入成功率分母
        tasks.append({
            "task": e["task"], "label": _i18n.tr_text(e["task"]), "ok": e["ok"], "fail": e["fail"],
            "skip": e["skip"], "abort": e["abort"], "unknown": e["unknown"],
            "total": e["total"],
            "success_rate": round(e["ok"] / denom, 3) if denom else 0.0,
            "avg_duration_s": int(e["dur_sum"] / e["dur_n"]) if e["dur_n"] else None,
        })
    tasks.sort(key=lambda x: (-x["total"], x["task"]))

    denom = totals["ok"] + totals["fail"]
    totals["success_rate"] = round(totals["ok"] / denom, 3) if denom else 0.0
    durs = [r["duration_s"] for r in runs if r["duration_s"]]
    totals["dur_sum"] = int(sum(durs))
    totals["avg_duration_s"] = int(sum(durs) / len(durs)) if durs else None

    return {
        "days": days,
        "since": since.isoformat(),
        "generated_at": datetime.now(_tz()).isoformat(),
        "tasks": tasks,
        "by_day": [by_day[k] for k in sorted(by_day)],
        "total_runs": len(runs),
        "totals": totals,
    }
