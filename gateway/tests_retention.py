"""事件留存：过期清理 + 不能踩的四条安全约束。"""
import json
import os
import sqlite3
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from engine import retention


def _mk(root: Path, acc: str, name: str, age_days: int, now: datetime):
    """造一个文件，mtime 设为 now - age_days。"""
    d = root / acc
    d.mkdir(parents=True, exist_ok=True)
    p = d / name
    p.write_text('{"v":1,"seq":1}\n', encoding="utf-8")
    ts = (now - timedelta(days=age_days)).timestamp()
    os.utime(p, (ts, ts))
    return p


def _prune(root, days=30, now=None):
    return {p.name for p in retention.prune_ndjson(root, days, now)}


def test_cutoff_date():
    now = datetime(2026, 11, 30, 12, 0, tzinfo=timezone.utc)
    assert retention.cutoff_date(30, now) == "2026-10-31"
    assert retention.cutoff_date(14, now) == "2026-11-16"


def test_prunes_old_keeps_recent():
    now = datetime(2026, 11, 30, tzinfo=timezone.utc)
    with tempfile.TemporaryDirectory() as d:
        root = Path(d)
        _mk(root, "a", "old.ndjson", 40, now)
        _mk(root, "a", "recent.ndjson", 2, now)
        deleted = _prune(root, 30, now)
        assert "old.ndjson" in deleted, deleted
        assert "recent.ndjson" not in deleted, deleted
        assert (root / "a" / "recent.ndjson").exists()


def test_always_keeps_newest_per_account():
    """约束 3：哪怕全过期，每个账号也留最新的一个，保住 seq 推断来源。"""
    now = datetime(2026, 11, 30, tzinfo=timezone.utc)
    with tempfile.TemporaryDirectory() as d:
        root = Path(d)
        _mk(root, "a", "older.ndjson", 60, now)
        newest = _mk(root, "a", "newer.ndjson", 40, now)
        deleted = _prune(root, 30, now)
        assert "older.ndjson" in deleted, deleted
        assert "newer.ndjson" not in deleted, deleted
        assert newest.exists()


def test_never_touches_seq_files():
    """约束 1：seq / .seq.lock 删了会让 seq 从 0 重来并静默覆盖 DB 历史。"""
    now = datetime(2026, 11, 30, tzinfo=timezone.utc)
    with tempfile.TemporaryDirectory() as d:
        root = Path(d)
        _mk(root, "a", "old.ndjson", 40, now)
        _mk(root, "a", "recent.ndjson", 1, now)
        seq = root / "a" / "seq"
        seq.write_text("12345", encoding="utf-8")
        lock = root / "a" / ".seq.lock"
        lock.write_text("", encoding="utf-8")
        os.utime(seq, ((now - timedelta(days=99)).timestamp(),) * 2)
        _prune(root, 30, now)
        assert seq.exists() and seq.read_text() == "12345"
        assert lock.exists()


def test_only_ndjson():
    """约束 1：别的文件类型一律不碰。"""
    now = datetime(2026, 11, 30, tzinfo=timezone.utc)
    with tempfile.TemporaryDirectory() as d:
        root = Path(d)
        _mk(root, "a", "old.ndjson", 40, now)
        _mk(root, "a", "recent.ndjson", 1, now)
        _mk(root, "a", "notes.txt", 99, now)
        _prune(root, 30, now)
        assert (root / "a" / "notes.txt").exists()


def test_mtime_not_filename():
    """约束 2：按 mtime 判断。文件名里的日期可能是手工改的，不能信。"""
    now = datetime(2026, 11, 30, tzinfo=timezone.utc)
    with tempfile.TemporaryDirectory() as d:
        root = Path(d)
        # 名字是「今天」但内容其实是 40 天前的 -> 应删
        _mk(root, "a", "2026-11-30.ndjson", 40, now)
        # 名字是 1999 但刚写 -> 应留
        _mk(root, "a", "1999-01-01.ndjson", 0, now)
        _mk(root, "a", "fresh.ndjson", 1, now)  # 保底，让 newest 不是被删的那个
        deleted = _prune(root, 30, now)
        assert "2026-11-30.ndjson" in deleted, deleted
        assert "1999-01-01.ndjson" not in deleted, deleted


def test_removes_empty_account_dir():
    """账号目录里连一个 ndjson 都没有了，就该删掉，别留无数空目录。

    注意：只要还有 ndjson，「保留最新」规则会让目录非空 —— 这是刻意的。
    """
    now = datetime(2026, 11, 30, tzinfo=timezone.utc)
    with tempfile.TemporaryDirectory() as d:
        root = Path(d)
        (root / "ghost").mkdir()
        _prune(root, 30, now)
        assert not (root / "ghost").exists()


def test_dir_with_seq_survives():
    """有 seq 计数器的账号目录不能删 —— 那是 seq 单调性的依据。"""
    now = datetime(2026, 11, 30, tzinfo=timezone.utc)
    with tempfile.TemporaryDirectory() as d:
        root = Path(d)
        a = root / "alive"
        a.mkdir()
        (a / "seq").write_text("999", encoding="utf-8")
        _prune(root, 30, now)
        assert a.exists()
        assert (a / "seq").read_text() == "999"


def test_prune_db_dates():
    """约束 4：substr(ts,1,10) 兼容 Z 与 +08:00 两种 ISO 后缀。"""
    now = datetime(2026, 11, 30, tzinfo=timezone.utc)
    with tempfile.TemporaryDirectory() as d:
        con = sqlite3.connect(Path(d) / "t.db")
        con.execute("CREATE TABLE events (seq INTEGER, acc TEXT, ts TEXT, type TEXT, "
                    "payload TEXT, PRIMARY KEY(acc,seq))")
        rows = [
            (1, "a", "2026-09-01T10:00:00+08:00", "log", "{}"),   # 旧
            (2, "a", "2026-10-01T10:00:00Z", "log", "{}"),        # 旧（Z 后缀）
            (3, "a", "2026-11-28T10:00:00+08:00", "log", "{}"),   # 新
            (4, "a", "2026-11-30T10:00:00Z", "log", "{}"),        # 新（Z 后缀）
            (5, "a", None, "log", "{}"),                          # 畸形：保守保留
        ]
        con.executemany("INSERT INTO events VALUES(?,?,?,?,?)", rows)
        con.commit()
        n = retention.prune_db(con, 30, now)
        left = {r[0] for r in con.execute("SELECT seq FROM events")}
        assert n == 2, n
        assert left == {3, 4, 5}, left
        con.close()


def test_run_retention_missing_root_is_safe():
    now = datetime(2026, 11, 30, tzinfo=timezone.utc)
    with tempfile.TemporaryDirectory() as d:
        p = Path(d)
        con = sqlite3.connect(p / "t.db")
        con.execute("CREATE TABLE events (seq INTEGER, acc TEXT, ts TEXT, type TEXT, "
                    "payload TEXT, PRIMARY KEY(acc,seq))")
        con.commit(); con.close()
        summary = retention.run_retention([p / "does-not-exist"], p / "t.db", 30, now)
        assert summary == {"ndjson_files": 0, "db_rows": 0}, summary


def test_run_retention_counts():
    now = datetime(2026, 11, 30, tzinfo=timezone.utc)
    with tempfile.TemporaryDirectory() as d:
        p = Path(d)
        root = p / "ev"
        _mk(root, "a", "old.ndjson", 40, now)
        _mk(root, "a", "recent.ndjson", 1, now)
        con = sqlite3.connect(p / "t.db")
        con.execute("CREATE TABLE events (seq INTEGER, acc TEXT, ts TEXT, type TEXT, "
                    "payload TEXT, PRIMARY KEY(acc,seq))")
        con.execute("INSERT INTO events VALUES(1,'a','2026-09-01T00:00:00Z','log','{}')")
        con.commit(); con.close()
        summary = retention.run_retention([root], p / "t.db", 30, now)
        assert summary == {"ndjson_files": 1, "db_rows": 1}, summary


def test_init_db_sets_wal():
    """store.init_db() 必须真的把 DB 切到 WAL（不是只写了注释）。"""
    import engine.store as store
    store.init_db()
    con = sqlite3.connect(store.DB)
    mode = con.execute("PRAGMA journal_mode").fetchone()[0]
    con.close()
    assert mode.lower() == "wal", mode


def test_default_days_covers_attribution():
    """默认保留天数不能小于归因窗口，否则归因会静默失真。"""
    from engine import attribution
    assert retention.DEFAULT_RETENTION_DAYS >= attribution.LOOKBACK_DAYS


if __name__ == "__main__":
    fns = [(k, v) for k, v in sorted(globals().items()) if k.startswith("test_")]
    for name, fn in fns:
        fn(); print(f"✓ {name}")
    print(f"\n{len(fns)} passed")
