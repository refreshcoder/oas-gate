"""SQLite persistence for the Runner.

Kept separate from the legacy OAS event tables so an OAS outage can never
overwrite or silently mix Runner state with old OAS state.
"""
from __future__ import annotations

import json
import sqlite3
import time
import uuid
from datetime import datetime


def _now() -> str:
    return datetime.now().astimezone().isoformat(timespec="milliseconds")


class RunnerStore:
    def __init__(self, db_path):
        self.db_path = str(db_path)
        self.ensure_schema()

    def _con(self) -> sqlite3.Connection:
        con = sqlite3.connect(self.db_path, timeout=5)
        con.row_factory = sqlite3.Row
        con.execute("PRAGMA busy_timeout=5000")
        return con

    def ensure_schema(self) -> None:
        con = self._con()
        try:
            con.execute("PRAGMA journal_mode=WAL")
            con.executescript("""
            CREATE TABLE IF NOT EXISTS runner_control (
                id INTEGER PRIMARY KEY CHECK (id = 1),
                process_enabled INTEGER NOT NULL DEFAULT 0,
                emergency_stop INTEGER NOT NULL DEFAULT 0,
                stop_reason TEXT NOT NULL DEFAULT '',
                updated_at REAL NOT NULL
            );
            CREATE TABLE IF NOT EXISTS runner_accounts (
                acc TEXT PRIMARY KEY,
                enabled INTEGER NOT NULL DEFAULT 0,
                mode TEXT NOT NULL DEFAULT 'observe',
                runner_state TEXT NOT NULL DEFAULT 'DISABLED',
                playbook_id TEXT NOT NULL DEFAULT '',
                run_id TEXT NOT NULL DEFAULT '',
                step_index INTEGER NOT NULL DEFAULT 0,
                last_page TEXT NOT NULL DEFAULT '',
                last_error TEXT NOT NULL DEFAULT '',
                last_seen_at TEXT NOT NULL DEFAULT '',
                last_screenshot TEXT NOT NULL DEFAULT '',
                updated_at REAL NOT NULL
            );
            CREATE TABLE IF NOT EXISTS runner_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                ts TEXT NOT NULL,
                acc TEXT NOT NULL,
                type TEXT NOT NULL,
                data TEXT NOT NULL,
                origin TEXT NOT NULL DEFAULT 'runner'
            );
            CREATE INDEX IF NOT EXISTS idx_runner_events_acc_id
                ON runner_events(acc, id DESC);
            CREATE TABLE IF NOT EXISTS runner_actions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                run_id TEXT NOT NULL DEFAULT '',
                acc TEXT NOT NULL,
                ts TEXT NOT NULL,
                step_id TEXT NOT NULL DEFAULT '',
                kind TEXT NOT NULL,
                target TEXT NOT NULL DEFAULT '',
                risk TEXT NOT NULL DEFAULT 'low',
                approval_id TEXT NOT NULL DEFAULT '',
                source TEXT NOT NULL DEFAULT 'rule',
                page_before TEXT NOT NULL DEFAULT '',
                page_after TEXT NOT NULL DEFAULT '',
                result TEXT NOT NULL DEFAULT '',
                duration_ms INTEGER NOT NULL DEFAULT 0,
                error TEXT NOT NULL DEFAULT '',
                screenshot_before TEXT NOT NULL DEFAULT '',
                screenshot_after TEXT NOT NULL DEFAULT ''
            );
            CREATE TABLE IF NOT EXISTS runner_approvals (
                id TEXT PRIMARY KEY,
                acc TEXT NOT NULL,
                run_id TEXT NOT NULL DEFAULT '',
                step_id TEXT NOT NULL DEFAULT '',
                proposal_json TEXT NOT NULL DEFAULT '{}',
                page TEXT NOT NULL DEFAULT '',
                confidence REAL NOT NULL DEFAULT 0,
                risk TEXT NOT NULL DEFAULT 'low',
                status TEXT NOT NULL DEFAULT 'pending',
                reason TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                decided_at TEXT NOT NULL DEFAULT '',
                expires_at TEXT NOT NULL DEFAULT ''
            );
            CREATE TABLE IF NOT EXISTS runner_service (
                id INTEGER PRIMARY KEY CHECK (id = 1),
                pid INTEGER,
                heartbeat_at REAL NOT NULL DEFAULT 0
            );
            CREATE TABLE IF NOT EXISTS runner_requests (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                acc TEXT NOT NULL,
                action_id TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'requested',
                created_at TEXT NOT NULL,
                processed_at TEXT NOT NULL DEFAULT ''
            );
            """)
            # Lightweight migration for DBs created before screenshot paths
            # were added to runner_actions.
            cols = {r[1] for r in con.execute("PRAGMA table_info(runner_actions)")}
            if "screenshot_before" not in cols:
                con.execute("ALTER TABLE runner_actions ADD COLUMN screenshot_before TEXT NOT NULL DEFAULT ''")
            if "screenshot_after" not in cols:
                con.execute("ALTER TABLE runner_actions ADD COLUMN screenshot_after TEXT NOT NULL DEFAULT ''")
            con.execute(
                "INSERT OR IGNORE INTO runner_control(id,updated_at) VALUES(1,?)",
                (time.time(),))
            con.commit()
        finally:
            con.close()

    # ---------- controls ----------
    def control(self) -> dict:
        con = self._con()
        try:
            r = con.execute("SELECT * FROM runner_control WHERE id=1").fetchone()
            return dict(r) if r else {}
        finally:
            con.close()

    def set_control(self, **fields) -> dict:
        allowed = {"process_enabled", "emergency_stop", "stop_reason"}
        vals = {k: v for k, v in fields.items() if k in allowed}
        if not vals:
            return self.control()
        vals["updated_at"] = time.time()
        sets = ", ".join(f"{k}=?" for k in vals)
        con = self._con()
        try:
            con.execute(f"UPDATE runner_control SET {sets} WHERE id=1", tuple(vals.values()))
            con.commit()
        finally:
            con.close()
        return self.control()

    def emergency_stop(self, reason: str = "manual emergency stop") -> dict:
        return self.set_control(emergency_stop=1, stop_reason=reason)

    def emergency_resume(self) -> dict:
        return self.set_control(emergency_stop=0, stop_reason="")

    # ---------- accounts ----------
    def ensure_account(self, acc: str) -> dict:
        con = self._con()
        try:
            con.execute(
                "INSERT OR IGNORE INTO runner_accounts(acc,updated_at) VALUES(?,?)",
                (acc, time.time()))
            con.commit()
        finally:
            con.close()
        return self.account(acc) or {}

    def account(self, acc: str) -> dict | None:
        con = self._con()
        try:
            r = con.execute("SELECT * FROM runner_accounts WHERE acc=?", (acc,)).fetchone()
            return dict(r) if r else None
        finally:
            con.close()

    def accounts(self) -> list[dict]:
        con = self._con()
        try:
            return [dict(r) for r in con.execute(
                "SELECT * FROM runner_accounts ORDER BY acc").fetchall()]
        finally:
            con.close()

    def update_account(self, acc: str, **fields) -> dict:
        allowed = {
            "enabled", "mode", "runner_state", "playbook_id", "run_id",
            "step_index", "last_page", "last_error", "last_seen_at",
            "last_screenshot",
        }
        vals = {k: v for k, v in fields.items() if k in allowed}
        self.ensure_account(acc)
        if vals:
            vals["updated_at"] = time.time()
            sets = ", ".join(f"{k}=?" for k in vals)
            con = self._con()
            try:
                con.execute(f"UPDATE runner_accounts SET {sets} WHERE acc=?",
                            (*vals.values(), acc))
                con.commit()
            finally:
                con.close()
        return self.account(acc) or {}

    def pause(self, acc: str, reason: str = "manual pause") -> dict:
        return self.update_account(acc, runner_state="PAUSED_MANUAL",
                                   last_error=reason)

    def resume(self, acc: str) -> dict:
        a = self.ensure_account(acc)
        if a.get("runner_state") == "PAUSED_SAFETY":
            # Safety pauses require an explicit separate acknowledgement.
            raise ValueError("PAUSED_SAFETY requires explicit safety resume")
        return self.update_account(acc, runner_state="IDLE", last_error="")

    def start_observe(self, acc: str) -> dict:
        return self.start_account(acc, "observe")

    def start_account(self, acc: str, mode: str = "observe") -> dict:
        a = self.ensure_account(acc)
        if a.get("runner_state") == "PAUSED_SAFETY":
            raise ValueError("PAUSED_SAFETY must be acknowledged before start")
        if mode not in ("observe", "assist"):
            raise ValueError("unsupported mode")
        return self.update_account(
            acc, enabled=1, mode=mode, playbook_id=("observe" if mode == "observe" else ""),
            runner_state="IDLE", last_error="")

    def pause_safety(self, acc: str, reason: str) -> dict:
        return self.update_account(acc, runner_state="PAUSED_SAFETY",
                                   last_error=str(reason)[:500])

    def safety_resume(self, acc: str, reason: str = "manual safety ack") -> dict:
        a = self.ensure_account(acc)
        if a.get("runner_state") != "PAUSED_SAFETY":
            raise ValueError("account is not in PAUSED_SAFETY")
        if not reason.strip():
            raise ValueError("safety resume requires a reason")
        return self.update_account(acc, runner_state="IDLE", last_error="")

    # ---------- service heartbeat ----------
    def heartbeat(self, pid: int) -> None:
        con = self._con()
        try:
            con.execute(
                "INSERT INTO runner_service(id,pid,heartbeat_at) VALUES(1,?,?) "
                "ON CONFLICT(id) DO UPDATE SET pid=excluded.pid, heartbeat_at=excluded.heartbeat_at",
                (pid, time.time()))
            con.commit()
        finally:
            con.close()

    def service_heartbeat(self) -> dict:
        con = self._con()
        try:
            r = con.execute("SELECT * FROM runner_service WHERE id=1").fetchone()
            return dict(r) if r else {}
        finally:
            con.close()

    # ---------- events / actions ----------
    def add_event(self, acc: str, type_: str, data: dict,
                  origin: str = "runner") -> int:
        con = self._con()
        try:
            cur = con.execute(
                "INSERT INTO runner_events(ts,acc,type,data,origin) VALUES(?,?,?,?,?)",
                (_now(), acc, type_, json.dumps(data, ensure_ascii=False), origin))
            con.commit()
            return int(cur.lastrowid)
        finally:
            con.close()

    def events(self, acc: str, limit: int = 100) -> list[dict]:
        con = self._con()
        try:
            rows = con.execute(
                "SELECT * FROM runner_events WHERE acc=? ORDER BY id DESC LIMIT ?",
                (acc, max(1, min(500, int(limit))))).fetchall()
            out = []
            for r in rows:
                d = dict(r)
                try:
                    d["data"] = json.loads(d["data"])
                except Exception:  # noqa: BLE001
                    pass
                out.append(d)
            return out
        finally:
            con.close()

    def add_action(self, acc: str, **fields) -> int:
        allowed = {
            "run_id", "step_id", "kind", "target", "risk", "approval_id",
            "source", "page_before", "page_after", "result", "duration_ms", "error",
            "screenshot_before", "screenshot_after",
        }
        vals = {k: fields.get(k, "") for k in allowed}
        con = self._con()
        try:
            cur = con.execute(
                "INSERT INTO runner_actions(ts,acc," + ",".join(allowed) + ") "
                "VALUES(?,?," + ",".join("?" * len(allowed)) + ")",
                (_now(), acc, *(vals[k] for k in allowed)))
            con.commit()
            return int(cur.lastrowid)
        finally:
            con.close()

    def actions(self, acc: str, limit: int = 100) -> list[dict]:
        con = self._con()
        try:
            return [dict(r) for r in con.execute(
                "SELECT * FROM runner_actions WHERE acc=? ORDER BY id DESC LIMIT ?",
                (acc, max(1, min(500, int(limit))))).fetchall()]
        finally:
            con.close()

    # ---------- action requests / approvals ----------
    def request_action(self, acc: str, action_id: str) -> int:
        con = self._con()
        try:
            cur = con.execute(
                "INSERT INTO runner_requests(acc,action_id,status,created_at) VALUES(?,?,?,?)",
                (acc, action_id, "requested", _now()))
            con.commit()
            return int(cur.lastrowid)
        finally:
            con.close()

    def pending_request(self, acc: str) -> dict | None:
        con = self._con()
        try:
            r = con.execute(
                "SELECT * FROM runner_requests WHERE acc=? AND status='requested' "
                "ORDER BY id LIMIT 1", (acc,)).fetchone()
            return dict(r) if r else None
        finally:
            con.close()

    def finish_request(self, rid: int, status: str = "processed") -> None:
        con = self._con()
        try:
            con.execute("UPDATE runner_requests SET status=?, processed_at=? WHERE id=?",
                        (status, _now(), rid))
            con.commit()
        finally:
            con.close()

    def create_approval(self, acc: str, *, run_id: str, step_id: str,
                        proposal: dict, page: str, confidence: float,
                        risk: str, ttl_s: int = 300) -> str:
        aid = uuid.uuid4().hex[:12]
        now = time.time()
        created = _now()
        expires = datetime.fromtimestamp(now + ttl_s).astimezone().isoformat(
            timespec="milliseconds")
        con = self._con()
        try:
            con.execute(
                "INSERT INTO runner_approvals(id,acc,run_id,step_id,proposal_json,page,"
                "confidence,risk,status,created_at,expires_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                (aid, acc, run_id, step_id, json.dumps(proposal, ensure_ascii=False),
                 page, float(confidence), risk, "pending", created, expires))
            con.commit()
        finally:
            con.close()
        return aid

    def approval(self, aid: str) -> dict | None:
        con = self._con()
        try:
            r = con.execute("SELECT * FROM runner_approvals WHERE id=?", (aid,)).fetchone()
            if not r:
                return None
            d = dict(r)
            try:
                d["proposal"] = json.loads(d.get("proposal_json") or "{}")
            except Exception:  # noqa: BLE001
                d["proposal"] = {}
            return d
        finally:
            con.close()

    def pending_approval(self, acc: str) -> dict | None:
        con = self._con()
        try:
            r = con.execute(
                "SELECT * FROM runner_approvals WHERE acc=? AND status IN ('pending','approved') "
                "ORDER BY created_at LIMIT 1", (acc,)).fetchone()
            if not r:
                return None
            d = dict(r)
            try:
                d["proposal"] = json.loads(d.get("proposal_json") or "{}")
            except Exception:  # noqa: BLE001
                d["proposal"] = {}
            return d
        finally:
            con.close()

    def set_approval(self, aid: str, status: str, reason: str = "") -> dict | None:
        if status not in ("approved", "rejected", "expired", "executed", "failed"):
            raise ValueError("invalid approval status")
        con = self._con()
        try:
            con.execute(
                "UPDATE runner_approvals SET status=?, reason=?, decided_at=? WHERE id=?",
                (status, str(reason)[:500], _now(), aid))
            con.commit()
        finally:
            con.close()
        return self.approval(aid)

    def approvals(self, acc: str, limit: int = 50) -> list[dict]:
        con = self._con()
        try:
            rows = [dict(r) for r in con.execute(
                "SELECT * FROM runner_approvals WHERE acc=? ORDER BY created_at DESC LIMIT ?",
                (acc, max(1, min(200, int(limit))))).fetchall()]
            for d in rows:
                try:
                    d["proposal"] = json.loads(d.get("proposal_json") or "{}")
                except Exception:  # noqa: BLE001
                    d["proposal"] = {}
            return rows
        finally:
            con.close()
