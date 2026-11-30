"""AI 归因：判定有效性 + 样本不足不瞎给建议。"""
import sys, tempfile, sqlite3, json
from pathlib import Path
from datetime import datetime, timedelta, timezone
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import engine.attribution as A
import engine.store as S


def _setup(tmp: Path):
    old_db = S.DB
    old_a = A.DB
    S.DB = str(tmp / "t.db")
    A.DB = S.DB
    S.init_db()
    return old_db


def _add(acc, seq, typ, data, minutes_ago=0):
    ts = (datetime.now(timezone.utc) - timedelta(minutes=minutes_ago)).isoformat()
    con = sqlite3.connect(S.DB)
    con.execute("INSERT INTO events(acc,seq,ts,type,payload) VALUES(?,?,?,?,?)",
                (acc, seq, ts, typ,
                 json.dumps({"v": 1, "seq": seq, "ts": ts, "acc": acc, "type": typ, "data": data})))
    con.commit(); con.close()


def test_no_history_returns_none():
    with tempfile.TemporaryDirectory() as d:
        old = _setup(Path(d))
        try:
            assert A.suggestion_text("a", "NETWORK") is None
        finally:
            S.DB = old; A.DB = old


def test_below_min_samples_returns_none():
    """只试过 1-2 次不给建议：样本太少，归因不可靠。"""
    with tempfile.TemporaryDirectory() as d:
        old = _setup(Path(d))
        try:
            for i in range(2):
                _add("a", i * 2, "action.result", {"action": "retry", "ok": True}, i * 100 + 10)
            assert A.suggestion_text("a", "NETWORK") is None
        finally:
            S.DB = old; A.DB = old


def test_enough_samples_suggests():
    with tempfile.TemporaryDirectory() as d:
        old = _setup(Path(d))
        try:
            for i in range(3):
                _add("a", i * 2, "action.result", {"action": "retry", "ok": True}, i * 100 + 10)
            txt = A.suggestion_text("a", "NETWORK")
            assert txt and "重试" in txt and "3/3" in txt, txt
        finally:
            S.DB = old; A.DB = old


def test_failed_action_not_counted_as_resolved():
    with tempfile.TemporaryDirectory() as d:
        old = _setup(Path(d))
        try:
            for i in range(4):
                _add("a", i * 2, "action.result", {"action": "retry", "ok": False}, i * 100 + 10)
            # 全部失败 -> 归因为 0/4，不应给出建议（rate=0 但样本够，仍会返回；
            # 这里断言 resolved 确实是 0）
            hist = A.action_history("a", "NETWORK")
            assert hist["stats"]["retry"]["tried"] == 4
            assert hist["stats"]["retry"]["resolved"] == 0
        finally:
            S.DB = old; A.DB = old


def test_recurrence_means_not_resolved():
    """动作 ok=True 但 30 分钟内又报同一个错 -> 不算修好。

    这是本功能的核心判据：只看 action.result.ok 会误判
    （进程启动成功，但 30 秒后又崩了）。
    """
    with tempfile.TemporaryDirectory() as d:
        old = _setup(Path(d))
        try:
            # 3 次动作都 ok，但每次之后 5 分钟就复发
            for i in range(3):
                base = (i + 1) * 100
                _add("a", base, "action.result", {"action": "resume", "ok": True}, base + 10)
                _add("a", base + 1, "error", {"code": "HUMAN_TAKEOVER"}, base + 5)  # 5 分钟后复发
            hist = A.action_history("a", "HUMAN_TAKEOVER")
            st = hist["stats"]["resume"]
            assert st["tried"] == 3
            assert st["resolved"] == 0, f"复发了却算修好：{st}"
        finally:
            S.DB = old; A.DB = old


def test_no_recurrence_counts_as_resolved():
    with tempfile.TemporaryDirectory() as d:
        old = _setup(Path(d))
        try:
            for i in range(3):
                _add("a", i * 2, "action.result", {"action": "reconnect", "ok": True}, i * 100 + 10)
            hist = A.action_history("a", "EMULATOR_UNREACHABLE")
            assert hist["stats"]["reconnect"]["resolved"] == 3
            assert hist["best"]["action"] == "reconnect"
        finally:
            S.DB = old; A.DB = old


def test_start_stop_excluded():
    """手动启停不是"错误处置"，不能进归因。"""
    with tempfile.TemporaryDirectory() as d:
        old = _setup(Path(d))
        try:
            for i in range(5):
                _add("a", i, "action.result", {"action": "start", "ok": True}, i * 10)
            hist = A.action_history("a", "NETWORK")
            assert "start" not in hist["stats"]
        finally:
            S.DB = old; A.DB = old


def test_other_account_isolated():
    with tempfile.TemporaryDirectory() as d:
        old = _setup(Path(d))
        try:
            for i in range(3):
                _add("a", i, "action.result", {"action": "retry", "ok": True}, i * 10)
            assert A.suggestion_text("b", "NETWORK") is None
        finally:
            S.DB = old; A.DB = old


if __name__ == "__main__":
    fns = [(k, v) for k, v in sorted(globals().items()) if k.startswith("test_")]
    for name, fn in fns:
        fn(); print(f"✓ {name}")
    print(f"\n{len(fns)} passed")
