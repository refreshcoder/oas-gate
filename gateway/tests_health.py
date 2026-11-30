"""健康面板：只算真有的指标，且 REST/WS 一致。"""
import sys, tempfile, sqlite3, json, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def test_rel_time():
    import main
    from datetime import datetime, timezone, timedelta
    now = datetime.now(timezone.utc)
    assert "刚刚" in main._rel_time(now.isoformat())
    assert "分钟前" in main._rel_time((now - timedelta(minutes=5)).isoformat())
    assert "小时前" in main._rel_time((now - timedelta(hours=3)).isoformat())
    assert "天前" in main._rel_time((now - timedelta(days=2)).isoformat())
    # 解析失败不能抛
    assert main._rel_time(None) == ""
    assert main._rel_time("garbage") == ""


def test_health_has_three_rows():
    """三行都必须存在，即使没数据（用 — 占位而不是消失）。"""
    import main
    rows = main._health("nonexistent-acc", {})
    labels = [r[0] for r in rows]
    assert labels == ["游戏连接", "模拟器响应", "今日成功率", "今日完成", "上次失败"], labels
    # 无数据时不能是错误态
    for r in rows:
        assert len(r) == 3
        assert r[2] in ("ok", "warn", "dim")


def test_health_last_error_row():
    import main
    rt = {"last_error": {"code": "EMULATOR_UNREACHABLE", "at": None}}
    rows = main._health("x", rt)
    last = [r for r in rows if r[0] == "上次失败"][0]
    assert "模拟器未响应" in last[1]
    assert last[2] == "warn"


def test_health_done_count():
    import main
    rows = main._health("x", {"stats": {"done": 7}})
    done = [r for r in rows if r[0] == "今日完成"][0]
    assert "7" in done[1]
    assert done[2] == "ok"


def test_snapshot_and_rest_agree():
    """WS snapshot 与 REST 必须用同一套字段，否则刷新前后不一致。"""
    import main
    a = {"id": "t1", "name": "T1", "emu": "e", "state": "IDLE"}
    snap = main._snapshot_account("t1", a)
    for k in ("id", "name", "emu", "state", "last_seq", "current",
              "stats", "schedule", "queue", "issue", "health"):
        assert k in snap, f"缺字段 {k}"
    # last_seq 对未见过事件的账号必须给 0 而不是 KeyError
    assert isinstance(snap["last_seq"], int)


def test_snapshot_unknown_account_no_keyerror():
    """账号自动发现后可能不在 SEQ 里，直接索引会 KeyError（曾导致 WS 全挂）。"""
    import main
    a = {"id": "brand-new", "name": "新账号", "emu": "", "state": "IDLE"}
    snap = main._snapshot_account("brand-new", a)
    assert snap["last_seq"] == 0


def _iso_ago(minutes: int) -> str:
    from datetime import datetime, timezone, timedelta
    return (datetime.now(timezone.utc) - timedelta(minutes=minutes)).isoformat()


def test_game_running_ok():
    import main
    rows = main._health("x", {"device": {"package": "com.netease.onmyoji", "game_running": True}})
    row = [r for r in rows if r[0] == "游戏连接"][0]
    assert row[1] == "正常" and row[2] == "ok", row


def test_game_not_running():
    import main
    rows = main._health("x", {"device": {"package": "com.android.launcher3", "game_running": False}})
    row = [r for r in rows if r[0] == "游戏连接"][0]
    assert "未运行" in row[1] and row[2] == "warn", row
    assert "launcher3" in row[1]


def test_emulator_black_screen_recent():
    """最近黑屏 -> 出图异常。"""
    import main
    rows = main._health("x", {"device": {"last_black_at": _iso_ago(3)}})
    row = [r for r in rows if r[0] == "模拟器响应"][0]
    assert "出图异常" in row[1] and row[2] == "warn", row


def test_emulator_black_screen_stale():
    """30 分钟前的黑屏不该一直挂着吓人。"""
    import main
    rows = main._health("x", {"device": {"last_black_at": _iso_ago(30)}})
    row = [r for r in rows if r[0] == "模拟器响应"][0]
    assert row[1] == "正常", row


def test_emulator_adb_timeout_wins():
    """adb 超时比黑屏更严重，优先展示。"""
    import main
    rows = main._health("x", {"device": {"last_black_at": _iso_ago(2),
                                          "last_adb_at": _iso_ago(1)}})
    row = [r for r in rows if r[0] == "模拟器响应"][0]
    assert "adb" in row[1].lower(), row


def test_no_device_data_placeholder():
    import main
    rows = main._health("x", {})
    assert [r for r in rows if r[0] == "游戏连接"][0][2] == "dim"
    assert [r for r in rows if r[0] == "模拟器响应"][0][2] == "dim"


if __name__ == "__main__":
    fns = [(k, v) for k, v in sorted(globals().items()) if k.startswith("test_")]
    for name, fn in fns:
        fn(); print(f"✓ {name}")
    print(f"\n{len(fns)} passed")
