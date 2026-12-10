"""日报：按自然日汇总「任务次数 / 失败 / 资源收益」，可一键推 Server 酱。

数据来源都是真实事件，不编数：

- 任务：`task.started` + `task.finished`（与 `history.daily_stats` 同一套口径）；
- 收益：OAS local-patches 的 `RES_SNAPSHOT` 日志
  （`script.py:_yys_res_snapshot()` 每 60s 最多记一次，庭院页给
  `gold/jade/ap`，召唤页给 `ticket/paper/jade`）。
  做法：以「当天 00:00 前最后一次快照」为基线，取当天最后一次快照做差。

注意三个容易算错的地方（都在这里处理）：

1. 字段不是每页都有：庭院页没有 ticket/paper，召唤页没有 gold/ap。
   按字段各取各的，缺失就跳过，**不能把缺的当 0**。
2. 同值快照很多（60s 节流 + 站着不动）：只取首尾，不做累加。
3. 基线可能不存在（进程刚重启、当天没有历史快照）：退回「当天第一次快照」，
   并在结果里标记 `baseline="open"`，避免把半天当成一天。

对外入口：`GET /api/report/daily?date=YYYY-MM-DD&format=text`。
"""
from __future__ import annotations

import json
import re
import sqlite3
from datetime import date, datetime, timedelta

from engine.history import _parse, _tz, day_start, daily_stats, list_runs
from engine.store import DB
from engine import i18n as _i18n
from engine import issue_text

#: 日志里的资源快照。FORMAT: `RES_SNAPSHOT gold=112999999 jade=29103 ap=37000`
SNAPSHOT_RE = re.compile(r"RES_SNAPSHOT\s+(.+)")

#: 字段 -> 中文名。顺序即展示顺序。
FIELDS = (
    ("gold", "金币"),
    ("jade", "勾玉"),
    ("ap", "体力"),
    ("ticket", "蓝票"),
    ("paper", "厕纸"),
)


def parse_snapshot(text: str | None) -> dict[str, int] | None:
    """从一行日志里解析资源快照；不是快照行返回 None。"""
    m = SNAPSHOT_RE.search(text or "")
    if not m:
        return None
    out: dict[str, int] = {}
    for kv in m.group(1).split():
        k, _, v = kv.partition("=")
        if v.isdigit():
            out[k] = int(v)
    return out or None


def _events(acc: str, types: tuple[str, ...]) -> list[dict]:
    con = sqlite3.connect(DB)
    con.row_factory = sqlite3.Row
    q = f"SELECT payload FROM events WHERE acc=? AND type IN ({','.join('?' * len(types))})"
    rows = con.execute(q, (acc, *types)).fetchall()
    con.close()
    out = []
    for r in rows:
        try:
            out.append(json.loads(r["payload"]))
        except Exception:  # noqa: BLE001 - 单条坏数据不能毁掉整份日报
            continue
    return out


def daily_gains(acc: str, start: datetime, end: datetime,
                lookback: timedelta = timedelta(hours=12)) -> dict:
    """当天资源收益：字段各自取「00:00 前最后一条」为基线、「当天最后一条」为收盘。"""
    snaps: list[tuple[datetime, dict]] = []
    for evt in _events(acc, ("log",)):
        d = evt.get("data") or {}
        parsed = parse_snapshot(d.get("text"))
        if not parsed:
            continue
        dt = _parse(evt.get("ts"))
        if dt is None:
            continue
        if start - lookback <= dt < end:
            snaps.append((dt, parsed))
    snaps.sort(key=lambda x: x[0])

    in_day = [(dt, s) for dt, s in snaps if dt >= start]
    before = [(dt, s) for dt, s in snaps if dt < start]
    base = before[-1] if before else (in_day[0] if in_day else None)

    fields: dict[str, dict] = {}
    for key, label in FIELDS:
        if base is None:
            continue
        b = base[1].get(key)
        a = next((s[key] for dt, s in reversed(in_day) if key in s), None)
        if b is None or a is None:
            continue  # 这一页没这个字段，跳过而不是当 0
        fields[key] = {"label": label, "before": b, "after": a, "delta": a - b}

    return {
        "fields": fields,
        "snapshots": len(in_day),
        "first_at": in_day[0][0].isoformat() if in_day else None,
        "last_at": in_day[-1][0].isoformat() if in_day else None,
        "baseline_at": base[0].isoformat() if base else None,
        "baseline": "prev-day" if before else ("open" if in_day else "none"),
    }


def daily_errors(acc: str, start: datetime, end: datetime) -> list[dict]:
    """当天错误码计数（同一错误码连发多条由引擎去重，这里按事件计）。"""
    counts: dict[str, int] = {}
    for evt in _events(acc, ("error",)):
        dt = _parse(evt.get("ts"))
        if dt is None or not (start <= dt < end):
            continue
        code = (evt.get("data") or {}).get("code") or "UNKNOWN"
        counts[code] = counts.get(code, 0) + 1
    return [{"code": c, "count": n} for c, n in sorted(counts.items(), key=lambda x: -x[1])]


def build_account_report(acc: str, day: date) -> dict:
    """单个账号的一天。"""
    start = datetime.combine(day, datetime.min.time(), tzinfo=_tz())
    end = start + timedelta(days=1)
    # daily_stats 的 now 取当天 23:59:59，窗口就是这一天
    stats = daily_stats(acc, days=1, now=end - timedelta(seconds=1))
    totals = stats.get("totals") or {}
    tasks = stats.get("tasks") or []

    slowest = max((t for t in tasks if t.get("avg_duration_s")),
                  key=lambda t: t["avg_duration_s"], default=None)
    return {
        "id": acc,
        "date": day.isoformat(),
        "tasks": {
            "total": totals.get("total", 0),
            "ok": totals.get("ok", 0),
            "fail": totals.get("fail", 0),
            "skip": totals.get("skip", 0),
            "abort": totals.get("abort", 0),
            "unknown": totals.get("unknown", 0),
            "success_rate": totals.get("success_rate", 0.0),
            "avg_duration_s": totals.get("avg_duration_s"),
        },
        "top_tasks": sorted(tasks, key=lambda t: -t["total"])[:5],
        "slowest": slowest,
        "errors": daily_errors(acc, start, end),
        "gains": daily_gains(acc, start, end),
    }


def _dur(sec) -> str:
    if not sec:
        return "—"
    sec = int(sec)
    if sec < 60:
        return f"{sec}s"
    m, s = divmod(sec, 60)
    if m < 60:
        return f"{m}m{s:02d}s"
    h, m = divmod(m, 60)
    return f"{h}h{m:02d}m"


def _num(n: int) -> str:
    return f"{n:+,}" if n else "0"


def render_text(reports: list[dict], day: date) -> str:
    """渲染成可直接发 Server 酱的 markdown。"""
    lines = [f"## OAS 日报 · {day.isoformat()}", ""]
    if not reports:
        lines.append("（没有账号数据）")
        return "\n".join(lines)

    total_runs = sum(r["tasks"]["total"] for r in reports)
    total_ok = sum(r["tasks"]["ok"] for r in reports)
    total_fail = sum(r["tasks"]["fail"] for r in reports)
    denom = total_ok + total_fail
    rate = f"{total_ok / denom * 100:.1f}%" if denom else "—"
    lines.append(f"**合计**：{total_runs} 次任务 · 成功 {total_ok} · 失败 {total_fail} · 成功率 {rate}")
    lines.append("")

    for r in reports:
        t = r["tasks"]
        lines.append(f"**{r['id']}**")
        if t["total"]:
            d = t["ok"] + t["fail"]
            pct = f"{t['ok'] / d * 100:.1f}%" if d else "—"
            lines.append(f"- 任务：{t['total']} 次（成功 {t['ok']} · 失败 {t['fail']} · 成功率 {pct}）")
            if t["avg_duration_s"]:
                lines.append(f"- 耗时：平均 {_dur(t['avg_duration_s'])}"
                             + (f"，最久 {r['slowest'].get('label') or r['slowest']['task']} {_dur(r['slowest']['avg_duration_s'])}"
                                if r.get("slowest") else ""))
            broke = [f"{x.get('label') or x['task']}×{x['fail']}" for x in r["top_tasks"] if x["fail"]]
            if broke:
                lines.append("- 失败任务：" + " · ".join(broke[:5]))
        else:
            lines.append("- 任务：没有运行记录")

        g = r["gains"]
        fields = g.get("fields") or {}
        if fields:
            gain_txt = " · ".join(f"{v['label']} {_num(v['delta'])}" for v in fields.values())
            lines.append(f"- 收益：{gain_txt}")
        else:
            lines.append("- 收益：没有资源快照（OAS 未停在庭院/召唤页，或当天没跑）")

        if r["errors"]:
            lines.append("- 错误：" + " · ".join(f"{issue_text.title(e['code'])}×{e['count']}" for e in r["errors"][:5]))
        lines.append("")

    return "\n".join(lines).rstrip()


def build_report(day: date | None = None, accounts: list[str] | None = None) -> dict:
    """默认报「昨天」（00:00 推送时昨天刚好结束）。"""
    day = day or (datetime.now(_tz()).date() - timedelta(days=1))
    accounts = accounts or []
    reports = [build_account_report(a, day) for a in accounts]
    return {
        "date": day.isoformat(),
        "accounts": reports,
        "text": render_text(reports, day),
    }


# ───────────────────────── 单次任务运行详情 ─────────────────────────

_INVITE_RE = re.compile(r"(Invite|邀请|队友|队员|协战|接受.*邀请|Room can only invite)", re.I)
_INVITE_NOISE = re.compile(r"(Question|Answer|LETTER_|Set arg|PUT /|Switch friend list)", re.I)
_REWARD_RE = re.compile(
    r"(Get (all )?reward|Reward box|Extract .* finished|勾玉|体力|金币|蓝票|厕纸|"
    r"寮收获|获得|奖励|结算|CARD_NUM|BOX_EXP)", re.I)
_REWARD_NOISE = re.compile(r"(Click \(|Swipe \(|UI_UI_REWARD|问|Question)", re.I)
_CURRENCY_RE = re.compile(r"(勾玉|体力|金币|蓝票|厕纸|荣誉|勋章)\s*[+＋]\s*(\d+)")


def _run_events(acc: str, start_seq: int, end_seq: int) -> list[dict]:
    con = sqlite3.connect(DB)
    con.row_factory = sqlite3.Row
    rows = con.execute(
        "SELECT seq, ts, payload FROM events WHERE acc=? AND seq BETWEEN ? AND ? ORDER BY seq",
        (acc, start_seq, end_seq),
    ).fetchall()
    con.close()
    out = []
    for r in rows:
        try:
            evt = json.loads(r["payload"])
        except Exception:  # noqa: BLE001
            continue
        out.append(evt)
    return out


def _window_snapshots(acc: str, start: datetime, end: datetime) -> list[tuple[datetime, dict]]:
    lo = (start - timedelta(minutes=15)).isoformat()
    hi = (end + timedelta(minutes=15)).isoformat()
    con = sqlite3.connect(DB)
    con.row_factory = sqlite3.Row
    rows = con.execute(
        "SELECT ts, payload FROM events WHERE acc=? AND type='log' "
        "AND ts BETWEEN ? AND ? AND payload LIKE '%RES_SNAPSHOT%' ORDER BY ts",
        (acc, lo, hi),
    ).fetchall()
    con.close()
    out = []
    for r in rows:
        try:
            d = json.loads(r["payload"]).get("data") or {}
        except Exception:  # noqa: BLE001
            continue
        snap = parse_snapshot(d.get("text"))
        dt = _parse(r["ts"])
        if snap and dt:
            out.append((dt, snap))
    return out


def run_detail(acc: str, rid: str) -> dict | None:
    """一次运行（task.started → task.finished）的可读详情。

    内容包括：起止/耗时、关键步骤、资源收益（RES_SNAPSHOT 前后差值）、
    邀请相关日志、警告/错误。引擎日志不含被邀请玩家名，这里如实标注。
    """
    run = next((r for r in list_runs(acc, limit=50000) if str(r.get("id")) == str(rid)), None)
    if not run:
        return None
    start_seq = run.get("start_seq")
    end_seq = run.get("end_seq") or 0
    if not start_seq:
        return None

    started = _parse(run.get("started_at") or "")
    finished = _parse(run.get("at") or "")
    events = _run_events(acc, int(start_seq), int(end_seq))

    steps: list[dict] = []
    invite_lines: list[str] = []
    reward_lines: list[str] = []
    warnings: list[str] = []
    battles = 0
    seen: set[str] = set()

    for evt in events:
        typ = evt.get("type")
        d = evt.get("data") or {}
        ts = evt.get("ts") or ""
        if typ == "task.step":
            step = (d.get("step") or "").strip()
            if step:
                rel = None
                dt = _parse(ts)
                if dt and started:
                    rel = int((dt - started).total_seconds())
                steps.append({"t": ts, "step": step, "rel_s": rel})
            continue
        if typ != "log":
            continue
        text = (d.get("text") or "").strip()
        if not text:
            continue
        lv = (d.get("level") or "info").lower()
        if lv in ("warning", "error", "critical"):
            if text not in seen:
                seen.add(text)
                warnings.append(text)
        if _REWARD_RE.search(text) and not _REWARD_NOISE.search(text):
            if text not in seen:
                seen.add(text)
                reward_lines.append(text)
            if re.search(r"Get (all )?reward|Reward box", text, re.I):
                battles += 1
        if _INVITE_RE.search(text) and not _INVITE_NOISE.search(text):
            if text not in seen:
                seen.add(text)
                invite_lines.append(text)

    # 资源收益：取运行前后最近的两条 RES_SNAPSHOT
    fields: list[dict] = []
    before_at = after_at = None
    if started and finished:
        snaps = _window_snapshots(acc, started, finished)
        before = [x for x in snaps if x[0] <= started]
        after = [x for x in snaps if x[0] >= finished]
        if before and after:
            b_dt, b = before[-1]
            a_dt, a = after[0]
            before_at, after_at = b_dt.isoformat(), a_dt.isoformat()
            for key, label in FIELDS:
                if key in b and key in a:
                    fields.append({"key": key, "label": label,
                                   "before": b[key], "after": a[key],
                                   "delta": a[key] - b[key]})

    currencies = []
    for line in reward_lines:
        for name, num in _CURRENCY_RE.findall(line):
            currencies.append({"name": name, "value": int(num)})

    return {
        **run,
        "steps": steps,
        "invites": {
            "lines": invite_lines,
            "failed": sum(1 for x in invite_lines if re.search(r"fail|失败|not enter|No appear|room", x, re.I)),
            "note": "引擎只记录邀请动作/结果，不记录被邀请玩家名",
        },
        "rewards": {
            "fields": fields,
            "before_at": before_at,
            "after_at": after_at,
            "lines": reward_lines,
            "currencies": currencies,
            "battles": battles,
            "note": "资源收益按运行前后最近一次 RES_SNAPSHOT 估算，秒级任务可能落在同一分钟内",
        },
        "warnings": warnings[:12],
        "log_count": sum(1 for e in events if e.get("type") == "log"),
    }
