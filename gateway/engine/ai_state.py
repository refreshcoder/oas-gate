"""AI 运行状态的持久化：失败窗口、冷却、额度和决策记录。

这些状态原来只在 AiOps 的 dict 里，gateway 一重启就丢；现在落 SQLite，
重启后同一错误指纹仍然能累计，额度也不会被“重启刷额度”。
"""
from __future__ import annotations

import json
import sqlite3
import time
from datetime import datetime

from engine.store import DB


def _con() -> sqlite3.Connection:
    con = sqlite3.connect(DB, timeout=5)
    con.execute("PRAGMA busy_timeout=5000")
    con.executescript("""
    CREATE TABLE IF NOT EXISTS ai_failures (
        acc TEXT NOT NULL, fingerprint TEXT NOT NULL, ts REAL NOT NULL,
        PRIMARY KEY(acc, fingerprint, ts)
    );
    CREATE TABLE IF NOT EXISTS ai_cooldowns (
        acc TEXT NOT NULL, fingerprint TEXT NOT NULL, last_at REAL NOT NULL,
        PRIMARY KEY(acc, fingerprint)
    );
    CREATE TABLE IF NOT EXISTS ai_quota (
        day TEXT PRIMARY KEY, used INTEGER NOT NULL DEFAULT 0
    );
    CREATE TABLE IF NOT EXISTS ai_decisions (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        at TEXT NOT NULL, acc TEXT, code TEXT, fingerprint TEXT,
        action TEXT, confidence REAL, mode TEXT, stage TEXT,
        images INTEGER DEFAULT 0, executed INTEGER DEFAULT 0,
        result TEXT, error TEXT
    );
    """)
    return con


def _day(now: float | None = None) -> str:
    return time.strftime("%Y-%m-%d", time.localtime(now if now is not None else time.time()))


def record_failure(acc: str, fingerprint: str, window_s: float, now: float | None = None) -> int:
    now = now if now is not None else time.time()
    con = _con()
    try:
        con.execute("DELETE FROM ai_failures WHERE acc=? AND fingerprint=? AND ts < ?",
                    (acc, fingerprint, now - window_s))
        con.execute("INSERT OR REPLACE INTO ai_failures(acc,fingerprint,ts) VALUES(?,?,?)",
                    (acc, fingerprint, now))
        n = con.execute("SELECT COUNT(*) FROM ai_failures WHERE acc=? AND fingerprint=? AND ts >= ?",
                        (acc, fingerprint, now - window_s)).fetchone()[0]
        con.commit()
        return int(n)
    finally:
        con.close()


def count_failures(acc: str, fingerprint: str, window_s: float, now: float | None = None) -> int:
    now = now if now is not None else time.time()
    con = _con()
    try:
        return int(con.execute(
            "SELECT COUNT(*) FROM ai_failures WHERE acc=? AND fingerprint=? AND ts >= ?",
            (acc, fingerprint, now - window_s)).fetchone()[0])
    finally:
        con.close()


def last_trigger(acc: str, fingerprint: str) -> float:
    con = _con()
    try:
        row = con.execute("SELECT last_at FROM ai_cooldowns WHERE acc=? AND fingerprint=?",
                          (acc, fingerprint)).fetchone()
        return float(row[0]) if row else 0.0
    finally:
        con.close()


def mark_trigger(acc: str, fingerprint: str, now: float | None = None) -> None:
    now = now if now is not None else time.time()
    con = _con()
    try:
        con.execute("INSERT INTO ai_cooldowns(acc,fingerprint,last_at) VALUES(?,?,?) "
                    "ON CONFLICT(acc,fingerprint) DO UPDATE SET last_at=excluded.last_at",
                    (acc, fingerprint, now))
        con.commit()
    finally:
        con.close()


def quota_used(now: float | None = None) -> int:
    con = _con()
    try:
        row = con.execute("SELECT used FROM ai_quota WHERE day=?", (_day(now),)).fetchone()
        return int(row[0]) if row else 0
    finally:
        con.close()


def consume_quota(limit: int, now: float | None = None) -> bool:
    now = now if now is not None else time.time()
    day = _day(now)
    con = _con()
    try:
        con.execute("BEGIN IMMEDIATE")
        row = con.execute("SELECT used FROM ai_quota WHERE day=?", (day,)).fetchone()
        used = int(row[0]) if row else 0
        if used >= limit:
            con.rollback()
            return False
        con.execute("INSERT INTO ai_quota(day,used) VALUES(?,?) "
                    "ON CONFLICT(day) DO UPDATE SET used=excluded.used", (day, used + 1))
        con.commit()
        return True
    except Exception:  # noqa: BLE001
        con.rollback()
        raise
    finally:
        con.close()


def record_decision(*, acc: str, code: str, fingerprint: str, action: str | None,
                    confidence: float, mode: str, stage: str = "text",
                    images: int = 0, executed: bool = False,
                    result: str = "", error: str = "") -> None:
    con = _con()
    try:
        con.execute(
            "INSERT INTO ai_decisions(at,acc,code,fingerprint,action,confidence,mode,stage,images,executed,result,error) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
            (datetime.now().astimezone().isoformat(), acc, code, fingerprint, action,
             float(confidence or 0), mode, stage, int(images or 0), 1 if executed else 0,
             result[:1000], error[:1000]))
        con.commit()
    finally:
        con.close()


def recent_decisions(limit: int = 20) -> list[dict]:
    con = _con()
    con.row_factory = sqlite3.Row
    try:
        rows = con.execute("SELECT * FROM ai_decisions ORDER BY id DESC LIMIT ?",
                           (max(1, min(100, int(limit))),)).fetchall()
        return [dict(r) for r in rows]
    finally:
        con.close()
