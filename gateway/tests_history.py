"""历史统计口径回归测试（不依赖 FastAPI，只造 events 表）。

这些断言锁定的是「日报数字为什么和现实对不上」的四类根因：
1. 「今天」必须是本地自然日，不是最近 24 小时；
2. 「近 N 天」必须恰好 N 个桶，空白天也要有；
3. 缺 result 的事件算 unknown，不能算 ok；
4. started/finished 按任务名配对，并发时不串任务/串耗时。
"""
import json
import os
import sqlite3
import sys
import tempfile
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.setdefault("OAS_TZ", "Asia/Shanghai")

from engine import history  # noqa: E402
from engine import report  # noqa: E402

TZ = ZoneInfo("Asia/Shanghai")
DBF = Path(tempfile.mkdtemp()) / "history-test.db"
history.DB = DBF
report.DB = DBF


def _reset():
    con = sqlite3.connect(DBF)
    con.executescript(
        "DROP TABLE IF EXISTS events;"
        "CREATE TABLE events (seq INTEGER, acc TEXT, ts TEXT, type TEXT, payload TEXT,"
        " PRIMARY KEY(acc,seq));"
    )
    con.commit()
    con.close()


def _add(acc: str, seq: int, typ: str, dt: datetime, **data):
    ts = dt.isoformat()
    payload = {"seq": seq, "acc": acc, "ts": ts, "type": typ, "data": data}
    con = sqlite3.connect(DBF)
    con.execute("INSERT OR REPLACE INTO events VALUES (?,?,?,?,?)",
                (seq, acc, ts, typ, json.dumps(payload, ensure_ascii=False)))
    con.commit()
    con.close()


def _run(acc: str, seq: int, task: str, start: datetime, end: datetime,
         result: str | None = "ok", duration=None):
    _add(acc, seq, "task.started", start, task=task)
    data = {"task": task}
    if result is not None:
        data["result"] = result
    if duration is not None:
        data["duration_s"] = duration
    _add(acc, seq + 1, "task.finished", end, **data)


def test_pairing_by_task_name():
    """并发任务：后开始的先结束，也不能把耗时串到别人身上。"""
    _reset()
    t0 = datetime(2026, 12, 8, 9, 0, tzinfo=TZ)
    _add("a", 1, "task.started", t0, task="Orochi")
    _add("a", 2, "task.started", t0 + timedelta(seconds=30), task="Restart")
    _add("a", 3, "task.finished", t0 + timedelta(seconds=90), task="Restart", result="ok")
    _add("a", 4, "task.finished", t0 + timedelta(seconds=180), task="Orochi", result="fail")

    by = {r["task"]: r for r in history.list_runs("a", limit=10)}
    assert by["Restart"]["duration_s"] == 60, by["Restart"]
    assert by["Orochi"]["duration_s"] == 180, by["Orochi"]
    assert by["Orochi"]["result"] == "fail"


def test_orphan_finished_keeps_task_without_duration():
    """进程重启导致只有 finished：如实留空耗时，不猜。"""
    _reset()
    t0 = datetime(2026, 12, 8, 9, 0, tzinfo=TZ)
    _add("a", 1, "task.finished", t0, task="WantedQuests", result="fail")
    runs = history.list_runs("a", limit=10)
    assert len(runs) == 1
    assert runs[0]["task"] == "WantedQuests"
    assert runs[0]["result"] == "fail"
    assert runs[0]["duration_s"] is None


def test_missing_result_is_unknown_not_ok():
    """旧实现 `d.get("result") or (...)` 恒为 ok，会把未知算成功。"""
    _reset()
    t0 = datetime(2026, 12, 8, 9, 0, tzinfo=TZ)
    _run("a", 1, "AreaBoss", t0, t0 + timedelta(seconds=40), result=None)
    runs = history.list_runs("a", limit=10)
    assert runs[0]["result"] == "unknown", runs

    st = history.daily_stats("a", days=1, now=datetime(2026, 12, 8, 10, 0, tzinfo=TZ))
    assert st["totals"]["unknown"] == 1
    assert st["totals"]["ok"] == 0
    # 只有 unknown 时没有可算的成功率，必须是 0 而不是 100%
    assert st["totals"]["success_rate"] == 0.0


def test_today_is_calendar_day_not_rolling_24h():
    """昨天 23:59 的运行不能算进「今天」，否则概览与历史页对不上。"""
    _reset()
    now = datetime(2026, 12, 8, 10, 0, tzinfo=TZ)
    _run("a", 1, "Orochi", now - timedelta(hours=12), now - timedelta(hours=11, minutes=30),
         result="ok")
    _run("a", 3, "Orochi", now.replace(hour=0, minute=5), now.replace(hour=0, minute=6),
         result="fail")

    st = history.daily_stats("a", days=1, now=now)
    assert st["totals"]["total"] == 1, st["totals"]
    assert st["totals"]["ok"] == 0 and st["totals"]["fail"] == 1
    assert len(st["by_day"]) == 1
    assert st["by_day"][0]["date"] == "2026-12-08"
    assert st["by_day"][0]["total"] == 1


def test_days_has_exactly_n_buckets_and_zero_fills():
    """「近 7 天」必须正好 7 个桶（旧实现会给出 8 个，第一天还是半截）。"""
    _reset()
    now = datetime(2026, 12, 8, 10, 0, tzinfo=TZ)
    _run("a", 1, "Orochi", now.replace(hour=9), now.replace(hour=9, minute=30))

    st = history.daily_stats("a", days=7, now=now)
    dates = [d["date"] for d in st["by_day"]]
    assert dates == ["2026-12-02", "2026-12-03", "2026-12-04", "2026-12-05",
                     "2026-12-06", "2026-12-07", "2026-12-08"], dates
    assert st["by_day"][-1]["total"] == 1
    assert [d["total"] for d in st["by_day"][:-1]] == [0] * 6


def test_success_rate_excludes_skip_and_abort():
    """成功率分母只含 ok/fail；skip/abort 计入 total 但不拉低成功率。"""
    _reset()
    t0 = datetime(2026, 12, 8, 9, 0, tzinfo=TZ)
    for i, res in enumerate(("ok", "ok", "ok", "fail", "skip", "abort")):
        _run("a", i * 2 + 1, "Delegation", t0 + timedelta(minutes=i),
             t0 + timedelta(minutes=i, seconds=30), result=res)

    st = history.daily_stats("a", days=1, now=datetime(2026, 12, 8, 10, 0, tzinfo=TZ))
    task = st["tasks"][0]
    assert task["ok"] == 3 and task["fail"] == 1
    assert task["skip"] == 1 and task["abort"] == 1
    assert task["total"] == 6
    assert task["success_rate"] == 0.75, task
    assert st["totals"]["success_rate"] == 0.75


def test_avg_duration_uses_paired_elapsed():
    """tap 上报的 duration_s 恒为 null，平均耗时必须靠 started→finished 算。"""
    _reset()
    t0 = datetime(2026, 12, 8, 9, 0, tzinfo=TZ)
    _run("a", 1, "Hunt", t0, t0 + timedelta(seconds=60))
    _run("a", 3, "Hunt", t0 + timedelta(minutes=5), t0 + timedelta(minutes=7))

    st = history.daily_stats("a", days=1, now=datetime(2026, 12, 8, 10, 0, tzinfo=TZ))
    assert st["tasks"][0]["avg_duration_s"] == 90, st["tasks"]
    assert st["totals"]["avg_duration_s"] == 90


def test_run_window_matches_stats_window():
    """历史列表与统计必须用同一个窗口，否则同一页面上下两块数字对不上。"""
    _reset()
    now = datetime(2026, 12, 8, 10, 0, tzinfo=TZ)
    _run("a", 1, "Orochi", now - timedelta(days=6, hours=2), now - timedelta(days=6, hours=1))
    _run("a", 3, "Orochi", now - timedelta(days=7, hours=2), now - timedelta(days=7, hours=1))

    since = history.day_start(now) - timedelta(days=6)
    runs = history.list_runs("a", since=since, limit=100)
    assert len(runs) == 1, runs


def test_totals_expose_sum_not_just_avg():
    _reset()
    t0 = datetime(2026, 12, 8, 9, 0, tzinfo=TZ)
    _run("a", 1, "Orochi", t0, t0 + timedelta(seconds=60), duration=60)
    _run("a", 3, "Hunt", t0 + timedelta(minutes=5), t0 + timedelta(seconds=390), duration=90)
    d = history.daily_stats("a", days=1, now=t0 + timedelta(hours=2))
    assert d["totals"]["total"] == 2, d["totals"]
    assert d["totals"]["dur_sum"] == 150, d["totals"]
    assert d["totals"]["avg_duration_s"] == 75, d["totals"]


if __name__ == "__main__":
    fns = [(k, v) for k, v in sorted(globals().items()) if k.startswith("test_")]
    for name, fn in fns:
        fn()
        print(f"✓ {name}")
    print(f"\n{len(fns)} passed")


def test_run_detail():
    """一次运行的详情：耗时 / 步骤 / 邀请 / 收益快照差值 / 告警。"""
    _reset()
    start = datetime(2026, 12, 10, 10, 0, 0, tzinfo=TZ)
    end = start + timedelta(minutes=2)
    _add("A", 1, "log", start - timedelta(minutes=1), level="info",
         text="RES_SNAPSHOT gold=100 jade=50 ap=20")
    _add("A", 2, "task.started", start, task="WantedQuests")
    _add("A", 3, "task.step", start + timedelta(seconds=10), step="前往 庭院")
    _add("A", 4, "log", start + timedelta(seconds=20), level="info",
         text="Invite friend 1 failed")
    _add("A", 5, "log", start + timedelta(seconds=30), level="info",
         text="Get reward success 勾玉 +30")
    _add("A", 6, "log", start + timedelta(seconds=40), level="warning",
         text="something odd")
    _add("A", 7, "log", end + timedelta(minutes=1), level="info",
         text="RES_SNAPSHOT gold=100 jade=80 ap=20")
    _add("A", 8, "task.finished", end, task="WantedQuests", result="ok")

    rid = history.list_runs("A")[0]["id"]
    d = report.run_detail("A", rid)
    assert d is not None, "detail should exist"
    assert d["duration_s"] == 120
    assert d["steps"] and d["steps"][0]["step"] == "前往 庭院"
    assert d["invites"]["failed"] == 1
    assert d["rewards"]["battles"] == 1
    jade = next(f for f in d["rewards"]["fields"] if f["key"] == "jade")
    assert jade["delta"] == 30, jade
    assert any("something odd" in w for w in d["warnings"])
