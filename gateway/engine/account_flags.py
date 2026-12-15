"""账号级用户开关，独立于 OAS 配置。

当前只有 interaction_paused：暂停 OASGate 对该账号的自动修复/AI/动作，
不停止 OAS 自己的任务。使用 SQLite 持久化，gateway 重启不丢。
"""
from __future__ import annotations

import sqlite3
import time

from engine.store import DB


def _con():
    con = sqlite3.connect(DB, timeout=5)
    con.execute("PRAGMA busy_timeout=5000")
    con.execute("""
        CREATE TABLE IF NOT EXISTS account_flags (
            acc TEXT PRIMARY KEY,
            interaction_paused INTEGER NOT NULL DEFAULT 0,
            updated_at REAL NOT NULL
        )
    """)
    return con


def get(acc: str) -> bool:
    con = _con()
    try:
        row = con.execute("SELECT interaction_paused FROM account_flags WHERE acc=?", (acc,)).fetchone()
        return bool(row[0]) if row else False
    finally:
        con.close()


def set_paused(acc: str, paused: bool) -> bool:
    con = _con()
    try:
        con.execute(
            "INSERT INTO account_flags(acc,interaction_paused,updated_at) VALUES(?,?,?) "
            "ON CONFLICT(acc) DO UPDATE SET interaction_paused=excluded.interaction_paused, updated_at=excluded.updated_at",
            (acc, 1 if paused else 0, time.time()))
        con.commit()
        return bool(paused)
    finally:
        con.close()


def paused_accounts() -> set[str]:
    con = _con()
    try:
        return {r[0] for r in con.execute("SELECT acc FROM account_flags WHERE interaction_paused=1")}
    finally:
        con.close()
