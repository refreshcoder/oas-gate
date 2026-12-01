"""时间轴调度投影：day 必须实时算，排序必须按完整时刻。

两个真实 bug 的回归测试（见 projection.project_schedule 的注释）：
  1. day 被冻结在 schedule.changed 事件到达的那一刻 -> 过夜后全变「明日」
  2. 排序只比 HH:MM -> 明天 09:00 排到今天 15:00 前面
"""
import sys
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from engine import projection as P


def _d(*items):
    """造 get_schedule_data() 形状。items: (status, name, datetime)"""
    out = {"running": {}, "pending": [], "waiting": []}
    for status, name, dt in items:
        rec = {"name": name, "next_run": str(dt)}
        if status == "running":
            out["running"] = rec
        elif status == "planned":
            out["pending"].append(rec)
        else:
            out["waiting"].append(rec)
    return out


def test_day_is_relative_to_now_not_frozen():
    """同一份数据，不同 now -> day 不同。这正是「过夜后全变明日」的修复点。"""
    today_pm = datetime(2026, 12, 1, 15, 0)
    data = _d(("planned", "Orochi", today_pm))

    # 昨晚 23:50 看：是明天
    last_night = datetime(2026, 11, 30, 23, 50)
    assert P.project_schedule(data, now=last_night)[0]["day"] == "明日"

    # 今天下午看：必须是今天（旧实现会一直返回「明日」）
    today_noon = datetime(2026, 12, 1, 12, 0)
    assert P.project_schedule(data, now=today_noon)[0]["day"] == "今天"


def test_day_labels():
    base = datetime(2026, 12, 1, 12, 0)
    cases = [
        (datetime(2026, 12, 1, 15, 0), "今天"),
        (datetime(2026, 12, 2, 9, 0), "明日"),
        (datetime(2026, 11, 30, 9, 0), "昨日"),
        (datetime(2026, 12, 5, 9, 0), "12-05"),
    ]
    for dt, want in cases:
        got = P.project_schedule(_d(("planned", "T", dt)), now=base)[0]["day"]
        assert got == want, (dt, got, want)


def test_sort_by_full_datetime():
    """今天 15:00 必须排在明天 09:00 前面（旧实现按 HH:MM 会反过来）。"""
    base = datetime(2026, 12, 1, 12, 0)
    data = _d(
        ("planned", "TomorrowAM", datetime(2026, 12, 2, 9, 0)),
        ("planned", "TodayPM", datetime(2026, 12, 1, 15, 0)),
    )
    got = [b["task"] for b in P.project_schedule(data, now=base)]
    assert got == ["TodayPM", "TomorrowAM"], got


def test_statuses():
    base = datetime(2026, 12, 1, 12, 0)
    data = _d(
        ("running", "Now", datetime(2026, 12, 1, 13, 0)),
        ("planned", "Next", datetime(2026, 12, 1, 14, 0)),
        ("waiting", "Later", datetime(2026, 12, 1, 16, 0)),
    )
    by = {b["task"]: b["st"] for b in P.project_schedule(data, now=base)}
    assert by == {"Now": "running", "Next": "planned", "Later": "waiting"}, by


def test_bad_entries_skipped():
    base = datetime(2026, 12, 1, 12, 0)
    data = {"running": {}, "waiting": [], "pending": [
        {"name": "", "next_run": "2026-12-01 15:00:00"},        # 无名
        {"name": "Bad", "next_run": "not-a-date"},              # 坏时间
        {"name": "Good", "next_run": "2026-12-01 15:00:00"},
    ]}
    got = P.project_schedule(data, now=base)
    assert [b["task"] for b in got] == ["Good"], got


def test_empty_schedule():
    assert P.project_schedule({"running": {}, "pending": [], "waiting": []}) == []
    assert P.project_schedule({}) == []


def test_snapshot_recomputes_from_raw():
    """rt 里缓存的 schedule 可能是过夜前的旧标签；snapshot 必须用 raw 重算。"""
    today_pm = datetime.now().replace(hour=15, minute=0, second=0, microsecond=0)
    raw = _d(("planned", "Orochi", today_pm))
    rt = {
        "current": {"task": "—", "step": "等待事件", "progress": 0, "startedAt": 0},
        "stats": {"done": 0, "ok": 0, "fail": 0, "avg": "—"},
        "schedule": [{"task": "Orochi", "s": "15:00", "st": "planned",
                      "day": "明日", "next_run": str(today_pm)}],   # 过期的旧标签
        "schedule_raw": raw,
        "queue": [],
    }
    snap = P.snapshot_account("t", {"id": "t", "name": "t", "emu": "", "state": "IDLE"}, rt, 0)
    assert snap["schedule"][0]["day"] == "今天", snap["schedule"]


def test_snapshot_falls_back_to_cached_when_no_raw():
    rt = {
        "current": {"task": "—", "step": "—", "progress": 0, "startedAt": 0},
        "stats": {"done": 0, "ok": 0, "fail": 0, "avg": "—"},
        "schedule": [{"task": "X", "s": "09:00", "st": "planned", "day": "今天"}],
        "queue": [],
    }
    snap = P.snapshot_account("t", {"id": "t", "name": "t", "emu": "", "state": "IDLE"}, rt, 0)
    assert snap["schedule"] == rt["schedule"]


def test_no_internal_sort_key_leaks():
    """_t 是排序用的内部键，不能出现在下发给前端的结构里。"""
    base = datetime(2026, 12, 1, 12, 0)
    got = P.project_schedule(_d(("planned", "T", datetime(2026, 12, 1, 15, 0))), now=base)
    assert "_t" not in got[0], got[0]
    for k in ("task", "s", "st", "day", "next_run"):
        assert k in got[0], (k, got[0])


def test_restore_runtime_after_restart():
    """重启后从 DB 恢复最后一次调度，否则时间轴会空到下次事件。"""
    import main
    from engine.store import append_event

    aid = "__restore_test__"
    today_pm = datetime.now().replace(hour=15, minute=0, second=0, microsecond=0)
    raw = _d(("planned", "Orochi", today_pm))
    main.ACCOUNTS[aid] = {"id": aid, "name": aid, "emu": "", "state": "IDLE"}
    append_event(aid, {"v": 1, "seq": 900001, "ts": datetime.now().astimezone().isoformat(),
                       "acc": aid, "run": None, "type": "schedule.changed",
                       "span": None, "parent": None, "data": raw})
    main.RUNTIME.pop(aid, None)          # 模拟重启后内存清空
    try:
        main.restore_runtime()
        rt = main._project(aid)
        assert rt.get("schedule_raw"), "未恢复 raw"
        # 恢复后投影仍是实时算的 day
        snap = main._snapshot_account(aid, main.ACCOUNTS[aid])
        assert snap["schedule"][0]["day"] == "今天", snap["schedule"]
    finally:
        main.ACCOUNTS.pop(aid, None)
        main.RUNTIME.pop(aid, None)
        import sqlite3
        con = sqlite3.connect(main.DB)
        con.execute("DELETE FROM events WHERE acc=?", (aid,))
        con.commit(); con.close()


if __name__ == "__main__":
    fns = [(k, v) for k, v in sorted(globals().items()) if k.startswith("test_")]
    for name, fn in fns:
        fn(); print(f"✓ {name}")
    print(f"\n{len(fns)} passed")
