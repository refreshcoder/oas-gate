"""日报生成回归测试：资源快照解析、按天收益、错误归组、文本渲染。

重点锁三件事（也是日报最容易算错的地方）：
1. 字段按页缺省，缺的不能当 0（否则收益会出现 -112999999 这种数）；
2. 同值快照只取首尾，不累加；
3. 基线取「当天 00:00 前最后一条」，没有基线要显式标记，而不是当成 0。
"""
import json
import os
import sqlite3
import sys
import tempfile
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.setdefault("OAS_TZ", "Asia/Shanghai")

from engine import history, report  # noqa: E402

TZ = ZoneInfo("Asia/Shanghai")
DBF = Path(tempfile.mkdtemp()) / "report-test.db"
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


def _run(acc, seq, task, start, end, result="ok"):
    _add(acc, seq, "task.started", start, task=task)
    _add(acc, seq + 1, "task.finished", end, task=task, result=result)


DAY = date(2026, 12, 8)


def test_parse_snapshot_variants():
    assert report.parse_snapshot("RES_SNAPSHOT gold=100 jade=5 ap=50") == {"gold": 100, "jade": 5, "ap": 50}
    assert report.parse_snapshot("[INFO] RES_SNAPSHOT ticket=10 paper=20 jade=5") == {"ticket": 10, "paper": 20, "jade": 5}
    assert report.parse_snapshot("RES_SNAPSHOT") is None
    assert report.parse_snapshot("random log line") is None


def test_gains_uses_prev_day_baseline_and_last_snapshot():
    _reset()
    _add("a", 1, "log", datetime(2026, 12, 7, 23, 50, tzinfo=TZ),
         level="info", text="RES_SNAPSHOT gold=100 jade=5 ap=50")
    _add("a", 2, "log", datetime(2026, 12, 8, 0, 5, tzinfo=TZ),
         level="info", text="RES_SNAPSHOT gold=120 jade=7 ap=40")
    _add("a", 3, "log", datetime(2026, 12, 8, 12, 0, tzinfo=TZ),
         level="info", text="RES_SNAPSHOT gold=130")
    _add("a", 4, "log", datetime(2026, 12, 8, 23, 0, tzinfo=TZ),
         level="info", text="RES_SNAPSHOT gold=150 jade=9 ap=60")

    g = report.daily_gains("a", datetime.combine(DAY, datetime.min.time(), tzinfo=TZ),
                           datetime.combine(DAY, datetime.max.time(), tzinfo=TZ))
    assert g["fields"]["gold"]["delta"] == 50, g
    assert g["fields"]["jade"]["delta"] == 4
    assert g["fields"]["ap"]["delta"] == 10
    assert g["baseline"] == "prev-day"
    assert g["snapshots"] == 3  # 昨天的基线不算当天快照


def test_gains_missing_field_is_skipped_not_zero():
    """召唤页没有 gold/ap：缺的字段必须整条缺席，不能算成 0 导致 -112999999。"""
    _reset()
    _add("a", 1, "log", datetime(2026, 12, 8, 1, 0, tzinfo=TZ),
         level="info", text="RES_SNAPSHOT ticket=10 paper=20 jade=5")
    g = report.daily_gains("a", datetime.combine(DAY, datetime.min.time(), tzinfo=TZ),
                           datetime.combine(DAY, datetime.max.time(), tzinfo=TZ))
    assert "gold" not in g["fields"]
    assert "ticket" in g["fields"] and g["fields"]["ticket"]["delta"] == 0


def test_gains_open_baseline_is_flagged():
    """当天没有 00:00 前的快照时用首条当基线，但必须标 open，别假装是全天收益。"""
    _reset()
    _add("a", 1, "log", datetime(2026, 12, 8, 9, 0, tzinfo=TZ),
         level="info", text="RES_SNAPSHOT gold=100")
    _add("a", 2, "log", datetime(2026, 12, 8, 20, 0, tzinfo=TZ),
         level="info", text="RES_SNAPSHOT gold=140")
    g = report.daily_gains("a", datetime.combine(DAY, datetime.min.time(), tzinfo=TZ),
                           datetime.combine(DAY, datetime.max.time(), tzinfo=TZ))
    assert g["baseline"] == "open"
    assert g["fields"]["gold"]["delta"] == 40


def test_gains_no_snapshot():
    _reset()
    g = report.daily_gains("a", datetime.combine(DAY, datetime.min.time(), tzinfo=TZ),
                           datetime.combine(DAY, datetime.max.time(), tzinfo=TZ))
    assert g["baseline"] == "none"
    assert g["fields"] == {}


def test_errors_grouped_and_window_filtered():
    _reset()
    _add("a", 1, "error", datetime(2026, 12, 8, 10, 0, tzinfo=TZ), code="GAME_CRASHED")
    _add("a", 2, "error", datetime(2026, 12, 8, 11, 0, tzinfo=TZ), code="GAME_CRASHED")
    _add("a", 3, "error", datetime(2026, 12, 8, 12, 0, tzinfo=TZ), code="HUMAN_TAKEOVER")
    _add("a", 4, "error", datetime(2026, 12, 7, 23, 0, tzinfo=TZ), code="GAME_CRASHED")  # 昨天
    errs = report.daily_errors("a", datetime.combine(DAY, datetime.min.time(), tzinfo=TZ),
                               datetime.combine(DAY, datetime.max.time(), tzinfo=TZ))
    assert errs[0] == {"code": "GAME_CRASHED", "count": 2}
    assert {"code": "HUMAN_TAKEOVER", "count": 1} in errs
    assert sum(e["count"] for e in errs) == 3


def test_build_and_render_report():
    _reset()
    base = datetime(2026, 12, 8, 0, 0, tzinfo=TZ)
    _add("LEVEL", 1, "log", base - timedelta(minutes=5), level="info",
         text="RES_SNAPSHOT gold=100 jade=10 ap=50")
    _add("LEVEL", 2, "log", base + timedelta(hours=1), level="info",
         text="RES_SNAPSHOT gold=200 jade=20 ap=80")
    _run("LEVEL", 3, "Orochi", base + timedelta(hours=1), base + timedelta(hours=1, minutes=5), "ok")
    _run("LEVEL", 5, "WantedQuests", base + timedelta(hours=2), base + timedelta(hours=2, minutes=1), "fail")
    _add("LEVEL", 7, "error", base + timedelta(hours=2, minutes=1), code="GAME_CRASHED")

    rep = report.build_report(DAY, ["LEVEL"])
    acc = rep["accounts"][0]
    assert acc["tasks"]["total"] == 2 and acc["tasks"]["ok"] == 1 and acc["tasks"]["fail"] == 1
    assert acc["gains"]["fields"]["gold"]["delta"] == 100
    assert acc["errors"][0]["code"] == "GAME_CRASHED"

    text = rep["text"]
    assert "OAS 日报 · 2026-12-08" in text
    assert "2 次" in text and "50.0%" in text
    assert "金币 +100" in text and "勾玉 +10" in text
    from engine import issue_text
    assert issue_text.title("GAME_CRASHED") in text      # 错误码也走中文兜底


def test_build_report_empty_account():
    _reset()
    rep = report.build_report(DAY, ["EMPTY"])
    assert rep["accounts"][0]["tasks"]["total"] == 0
    assert "没有运行记录" in rep["text"]


if __name__ == "__main__":
    fns = [(k, v) for k, v in sorted(globals().items()) if k.startswith("test_")]
    for name, fn in fns:
        fn()
        print(f"✓ {name}")
    print(f"\n{len(fns)} passed")
