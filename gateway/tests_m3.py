"""M3：截图端点 / 通知持久化 / 向导接口。"""
import sys, tempfile, sqlite3, json, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import engine.notifications as N
import engine.store as S
import engine.account_flags as F


def _fresh_db(tmp: Path):
    """把 store.DB 指向临时库。"""
    old = S.DB
    S.DB = str(tmp / "t.db")
    N.DB = S.DB
    F.DB = S.DB
    return old


def test_notif_aggregates_by_acc_and_code():
    with tempfile.TemporaryDirectory() as d:
        old = _fresh_db(Path(d))
        try:
            N.ensure_schema()
            S.init_db()
            now = __import__("datetime").datetime.now().astimezone().isoformat()
            con = sqlite3.connect(S.DB)
            for i in range(3):
                con.execute("INSERT INTO events(acc,seq,ts,type,payload) VALUES(?,?,?,?,?)",
                            ("a1", i, now, "error",
                             json.dumps({"origin": "process", "data": {"code": "NETWORK", "hint": f"h{i}"}})))
            con.commit(); con.close()
            items = N.list_notifications()
            assert len(items) == 1, items
            assert items[0]["count"] == 3
            assert items[0]["id"] == "a1:NETWORK"
            # hint 取最新
            assert items[0]["hint"] == "h2"
        finally:
            S.DB = old; N.DB = old; F.DB = old


def test_different_accounts_not_merged():
    with tempfile.TemporaryDirectory() as d:
        old = _fresh_db(Path(d))
        try:
            N.ensure_schema()
            S.init_db()
            now = __import__("datetime").datetime.now().astimezone().isoformat()
            con = sqlite3.connect(S.DB)
            for acc in ("a1", "a2"):
                con.execute("INSERT INTO events(acc,seq,ts,type,payload) VALUES(?,?,?,?,?)",
                            (acc, 1, now, "error", json.dumps({"origin": "process", "data": {"code": "NETWORK"}})))
            con.commit(); con.close()
            assert len(N.list_notifications()) == 2
        finally:
            S.DB = old; N.DB = old; F.DB = old


def test_mark_read_persists():
    with tempfile.TemporaryDirectory() as d:
        old = _fresh_db(Path(d))
        try:
            N.ensure_schema()
            S.init_db()
            now = __import__("datetime").datetime.now().astimezone().isoformat()
            con = sqlite3.connect(S.DB)
            con.execute("INSERT INTO events(acc,seq,ts,type,payload) VALUES(?,?,?,?,?)",
                        ("a1", 1, now, "error", json.dumps({"origin": "process", "data": {"code": "NETWORK"}})))
            con.commit(); con.close()
            assert N.unread_count() == 1
            assert N.mark_read(["a1:NETWORK"]) == 1
            assert N.unread_count() == 0
            # 再查一次仍是已读（持久化，不是内存）
            assert N.list_notifications()[0]["read"] is True
        finally:
            S.DB = old; N.DB = old; F.DB = old


def test_dismiss_hides():
    with tempfile.TemporaryDirectory() as d:
        old = _fresh_db(Path(d))
        try:
            N.ensure_schema()
            S.init_db()
            now = __import__("datetime").datetime.now().astimezone().isoformat()
            con = sqlite3.connect(S.DB)
            con.execute("INSERT INTO events(acc,seq,ts,type,payload) VALUES(?,?,?,?,?)",
                        ("a1", 1, now, "error", json.dumps({"origin": "process", "data": {"code": "X"}})))
            con.commit(); con.close()
            N.dismiss(["a1:X"])
            assert N.list_notifications() == []
            assert len(N.list_notifications(include_dismissed=True)) == 1
        finally:
            S.DB = old; N.DB = old; F.DB = old


def test_has_screenshot_flag():
    with tempfile.TemporaryDirectory() as d:
        old = _fresh_db(Path(d))
        try:
            N.ensure_schema()
            S.init_db()
            now = __import__("datetime").datetime.now().astimezone().isoformat()
            con = sqlite3.connect(S.DB)
            con.execute("INSERT INTO events(acc,seq,ts,type,payload) VALUES(?,?,?,?,?)",
                        ("a1", 1, now, "error",
                         json.dumps({"origin": "process", "data": {"code": "X", "screen_dir": "/a/b"}})))
            con.commit(); con.close()
            assert N.list_notifications()[0]["has_screenshot"] is True
        finally:
            S.DB = old; N.DB = old; F.DB = old


def test_routines_shape():
    import main
    assert 3 <= len(main.ROUTINES) <= 10
    ids = {r["id"] for r in main.ROUTINES}
    assert len(ids) == len(main.ROUTINES), "方案 id 不能重复"
    for r in main.ROUTINES:
        for k in ("id", "name", "desc", "tasks", "estimate_min"):
            assert k in r, (r["id"], k)
        assert isinstance(r["tasks"], list) and r["tasks"]


if __name__ == "__main__":
    # main 会 import 一堆东西；先建一个临时 DB 避免污染
    fns = [(k, v) for k, v in sorted(globals().items()) if k.startswith("test_")]
    for name, fn in fns:
        fn(); print(f"✓ {name}")
    print(f"\n{len(fns)} passed")
