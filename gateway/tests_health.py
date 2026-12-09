"""健康面板 / 账号投影：纯函数测试 + main 包装层一致性。

拆出 engine/projection.py 之后，大部分断言直接测纯函数，
不必 import main（不必起 FastAPI app）。
只有两处集成测试仍走 main，用来守住全局状态取值那一段（SEQ.get）。
"""
import sys, tempfile, sqlite3, json, time
from datetime import datetime, timezone, timedelta
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from engine import projection as P


def _rt(**kw):
    """造一个最小 rt（_project 的结果形状）。"""
    base = {"current": {"task": "—", "step": "等待事件", "progress": 0, "startedAt": 0},
            "stats": {"done": 0, "ok": 0, "fail": 0, "avg": "—"},
            "schedule": [], "queue": []}
    base.update(kw)
    return base


def _iso_ago(minutes: int) -> str:
    return (datetime.now(timezone.utc) - timedelta(minutes=minutes)).isoformat()


def test_rel_time():
    now = datetime.now(timezone.utc)
    assert "刚刚" in P.rel_time(now.isoformat())
    assert "分钟前" in P.rel_time((now - timedelta(minutes=5)).isoformat())
    assert "小时前" in P.rel_time((now - timedelta(hours=3)).isoformat())
    assert "天前" in P.rel_time((now - timedelta(days=2)).isoformat())
    # 解析失败 / 未来时间都不能抛
    assert P.rel_time(None) == ""
    assert P.rel_time("garbage") == ""
    assert P.rel_time((now + timedelta(days=1)).isoformat()) == ""


def test_health_has_five_rows():
    """五行都必须存在，即使没数据（用 — 占位而不是消失）。"""
    rows = P.health("nonexistent-acc", _rt())
    labels = [r[0] for r in rows]
    assert labels == ["游戏连接", "模拟器响应", "今日成功率", "今日完成", "上次失败"], labels
    for r in rows:
        assert len(r) == 3
        assert r[2] in ("ok", "warn", "dim")


def test_health_last_error_row():
    rt = _rt(last_error={"code": "EMULATOR_UNREACHABLE", "at": None})
    rows = P.health("x", rt)
    last = [r for r in rows if r[0] == "上次失败"][0]
    assert "模拟器未响应" in last[1]
    assert last[2] == "warn"


def _today(*, total=0, ok=0, fail=0, skip=0, abort=0, unknown=0):
    return {"totals": {"total": total, "ok": ok, "fail": fail, "skip": skip,
                       "abort": abort, "unknown": unknown,
                       "success_rate": 0.0, "avg_duration_s": None}}


def test_health_done_count_comes_from_today_stats():
    """「今日完成」必须来自按天统计，不能用进程内计数器（重启清零/跨天不清零）。"""
    rows = P.health("x", _rt(stats={"done": 999, "ok": 999, "fail": 0, "avg": "—"}),
                    stats=_today(total=7, ok=7))
    done = [r for r in rows if r[0] == "今日完成"][0]
    assert "7" in done[1], done
    assert done[2] == "ok"


def test_health_success_rate_excludes_skip_and_abort():
    """成功率 = ok/(ok+fail)，与 history.daily_stats 同口径。"""
    rows = P.health("x", _rt(), stats=_today(total=10, ok=3, fail=1, skip=6))
    rate = [r for r in rows if r[0] == "今日成功率"][0]
    assert rate[1] == "75.0%", rate
    assert rate[2] == "warn"


def test_health_no_runs_today():
    rows = P.health("x", _rt(), stats=_today())
    assert [r for r in rows if r[0] == "今日成功率"][0][1] == "—"
    assert [r for r in rows if r[0] == "今日完成"][0][1] == "0 项"


def test_snapshot_fields():
    """纯函数投影：字段齐全 + 与 REST 共用同一套（不需要 main）。"""
    a = {"id": "t1", "name": "T1", "emu": "e", "state": "IDLE"}
    snap = P.snapshot_account("t1", a, _rt(), 42)
    for k in ("id", "name", "emu", "state", "last_seq", "current",
              "stats", "schedule", "queue", "issue", "health", "transitions"):
        assert k in snap, f"缺字段 {k}"
    assert snap["last_seq"] == 42
    assert isinstance(snap["health"], list) and len(snap["health"]) == 5
    assert isinstance(snap["transitions"], list)


def test_snapshot_transitions_limited_to_five():
    """状态迁移只留最近 5 条，且新的在前。"""
    trs = [{"t": f"0{i}:00", "from": "A", "to": "B", "by": "engine", "why": ""}
           for i in range(8)]
    snap = P.snapshot_account("t", {"id": "t", "name": "t", "emu": "", "state": "IDLE"},
                              _rt(transitions=trs), 0)
    assert len(snap["transitions"]) == 5
    assert snap["transitions"][0]["t"] == "07:00"


def test_snapshot_issue_from_last_error():
    rt = _rt(last_error={"code": "HUMAN_TAKEOVER", "hint": "原文",
                         "actions": ["view_screenshot", "resume", "skip"]})
    snap = P.snapshot_account("t", {"id": "t", "name": "t", "emu": "", "state": "IDLE"}, rt, 0)
    issue = snap["issue"]
    assert issue["code"] == "HUMAN_TAKEOVER"
    assert "需要人工处理" in issue["title"]          # 中文，不是裸英文
    assert issue["desc"] and "原文" != issue["desc"]
    assert issue["actions"] == ["view_screenshot", "resume", "skip"]


# ── 集成：main 的薄包装（全局状态取值）──

def test_main_wrapper_matches_pure_function():
    """包装层必须逐字段等于纯函数结果，防止它悄悄漏字段。"""
    import main
    a = {"id": "t1", "name": "T1", "emu": "e", "state": "IDLE"}
    wrapped = main._snapshot_account("t1", a)
    pure = P.snapshot_account("t1", a, main._project("t1"), main.SEQ.get("t1", 0))
    assert wrapped == pure, (set(wrapped) ^ set(pure))


def test_snapshot_unknown_account_no_keyerror():
    """账号自动发现后可能不在 SEQ 里，直接索引会 KeyError（曾导致 WS 全挂）。"""
    import main
    a = {"id": "brand-new", "name": "新账号", "emu": "", "state": "IDLE"}
    snap = main._snapshot_account("brand-new", a)
    assert snap["last_seq"] == 0


def test_game_running_ok():
    rows = P.health("x", _rt(device={"package": "com.netease.onmyoji", "game_running": True}))
    row = [r for r in rows if r[0] == "游戏连接"][0]
    assert row[1] == "正常" and row[2] == "ok", row


def test_game_not_running():
    rows = P.health("x", _rt(device={"package": "com.android.launcher3", "game_running": False}))
    row = [r for r in rows if r[0] == "游戏连接"][0]
    assert "未运行" in row[1] and row[2] == "warn", row
    assert "launcher3" in row[1]


def test_emulator_black_screen_recent():
    """最近黑屏 -> 出图异常。"""
    rows = P.health("x", _rt(device={"last_black_at": _iso_ago(3)}))
    row = [r for r in rows if r[0] == "模拟器响应"][0]
    assert "出图异常" in row[1] and row[2] == "warn", row


def test_emulator_black_screen_stale():
    """30 分钟前的黑屏不该一直挂着吓人。"""
    rows = P.health("x", _rt(device={"last_black_at": _iso_ago(30)}))
    row = [r for r in rows if r[0] == "模拟器响应"][0]
    assert row[1] == "正常", row


def test_emulator_adb_timeout_wins():
    """adb 超时比黑屏更严重，优先展示。"""
    rows = P.health("x", _rt(device={"last_black_at": _iso_ago(2),
                                     "last_adb_at": _iso_ago(1)}))
    row = [r for r in rows if r[0] == "模拟器响应"][0]
    assert "adb" in row[1].lower(), row


def test_no_device_data_placeholder():
    rows = P.health("x", _rt())
    assert [r for r in rows if r[0] == "游戏连接"][0][2] == "dim"
    assert [r for r in rows if r[0] == "模拟器响应"][0][2] == "dim"


if __name__ == "__main__":
    fns = [(k, v) for k, v in sorted(globals().items()) if k.startswith("test_")]
    for name, fn in fns:
        fn(); print(f"✓ {name}")
    print(f"\n{len(fns)} passed")
