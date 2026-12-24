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

from . import settings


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
            CREATE TABLE IF NOT EXISTS runner_usage (
                acc TEXT PRIMARY KEY,
                minute_bucket INTEGER NOT NULL DEFAULT 0,
                minute_count INTEGER NOT NULL DEFAULT 0,
                last_action_at REAL NOT NULL DEFAULT 0,
                last_target TEXT NOT NULL DEFAULT '',
                day TEXT NOT NULL DEFAULT '',
                day_actions INTEGER NOT NULL DEFAULT 0,
                session_actions INTEGER NOT NULL DEFAULT 0,
                active_seconds REAL NOT NULL DEFAULT 0,
                session_started_at REAL NOT NULL DEFAULT 0,
                last_tick_at REAL NOT NULL DEFAULT 0
            );
            CREATE TABLE IF NOT EXISTS runner_runs (
                id TEXT PRIMARY KEY,
                acc TEXT NOT NULL,
                mode TEXT NOT NULL,
                playbook_id TEXT NOT NULL DEFAULT '',
                started_at TEXT NOT NULL,
                ended_at TEXT NOT NULL DEFAULT '',
                status TEXT NOT NULL DEFAULT 'running',
                step_count INTEGER NOT NULL DEFAULT 0,
                action_count INTEGER NOT NULL DEFAULT 0,
                stop_reason TEXT NOT NULL DEFAULT '',
                last_event_at TEXT NOT NULL DEFAULT ''
            );
            CREATE INDEX IF NOT EXISTS idx_runner_runs_acc
                ON runner_runs(acc, started_at DESC);
            CREATE TABLE IF NOT EXISTS runner_run_steps (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                run_id TEXT NOT NULL,
                acc TEXT NOT NULL,
                step_index INTEGER NOT NULL,
                action_id TEXT NOT NULL DEFAULT '',
                approval_id TEXT NOT NULL DEFAULT '',
                page_before TEXT NOT NULL DEFAULT '',
                page_after TEXT NOT NULL DEFAULT '',
                result TEXT NOT NULL DEFAULT 'proposed',
                duration_ms INTEGER NOT NULL DEFAULT 0,
                screenshot_before TEXT NOT NULL DEFAULT '',
                screenshot_after TEXT NOT NULL DEFAULT '',
                error TEXT NOT NULL DEFAULT '',
                ts TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_runner_run_steps_run
                ON runner_run_steps(run_id, step_index);
            CREATE TABLE IF NOT EXISTS runner_playbook_state (
                acc TEXT PRIMARY KEY,
                playbook_id TEXT NOT NULL,
                run_id TEXT NOT NULL DEFAULT '',
                step_index INTEGER NOT NULL DEFAULT 0,
                status TEXT NOT NULL DEFAULT 'running',
                approval_id TEXT NOT NULL DEFAULT '',
                retries INTEGER NOT NULL DEFAULT 0,
                started_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                last_error TEXT NOT NULL DEFAULT ''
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
        now = time.time()
        ts = _now()
        con = self._con()
        try:
            con.execute("BEGIN IMMEDIATE")
            con.execute(
                "UPDATE runner_control SET emergency_stop=1, stop_reason=?, updated_at=? WHERE id=1",
                (str(reason)[:500], now))
            con.execute(
                "UPDATE runner_run_steps SET result='expired', error='emergency stop' "
                "WHERE result='proposed' AND approval_id IN "
                "(SELECT id FROM runner_approvals WHERE status IN ('pending','approved'))")
            # Pending/approved actions must never survive an emergency stop.
            con.execute(
                "UPDATE runner_approvals SET status='expired', reason=?, decided_at=? "
                "WHERE status IN ('pending','approved')",
                (f"emergency stop: {str(reason)[:300]}", ts))
            con.execute(
                "UPDATE runner_requests SET status='cancelled', processed_at=? "
                "WHERE status='requested'", (ts,))
            con.execute(
                "UPDATE runner_accounts SET runner_state='PAUSED_SAFETY', "
                "last_error=?, updated_at=? WHERE runner_state='WAITING_APPROVAL'",
                (f"emergency stop: {str(reason)[:300]}", now))
            con.execute(
                "UPDATE runner_runs SET status='emergency_stop', ended_at=?, "
                "stop_reason=? WHERE status='running'",
                (ts, f"emergency stop: {str(reason)[:300]}"))
            con.execute(
                "UPDATE runner_playbook_state SET status='emergency_stop', "
                "last_error=?, updated_at=? WHERE status IN ('running','waiting_approval')",
                (f"emergency stop: {str(reason)[:300]}", now))
            con.commit()
        except Exception:
            con.rollback()
            raise
        finally:
            con.close()
        return self.control()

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
        self.stop_playbook(acc, "paused", reason)
        self.end_current_run(acc, "paused", reason)
        self.cancel_pending(acc, reason)
        self.end_session(acc)
        return self.update_account(acc, runner_state="PAUSED_MANUAL",
                                   last_error=reason)

    def resume(self, acc: str) -> dict:
        a = self.ensure_account(acc)
        if a.get("runner_state") == "PAUSED_SAFETY":
            # Safety pauses require an explicit separate acknowledgement.
            raise ValueError("PAUSED_SAFETY requires explicit safety resume")
        self.stop_playbook(acc, "resumed", "new session")
        self.cancel_pending(acc, "manual resume")
        self.start_session(acc)
        self.start_run(acc, str(a.get("mode") or "observe"),
                       str(a.get("playbook_id") or ""))
        return self.update_account(acc, runner_state="IDLE", last_error="")

    def start_observe(self, acc: str) -> dict:
        return self.start_account(acc, "observe")

    def start_account(self, acc: str, mode: str = "observe") -> dict:
        a = self.ensure_account(acc)
        if a.get("runner_state") == "PAUSED_SAFETY":
            raise ValueError("PAUSED_SAFETY must be acknowledged before start")
        if mode not in ("observe", "assist"):
            raise ValueError("unsupported mode")
        self.stop_playbook(acc, "restarted", "new start")
        self.end_current_run(acc, "restarted", "new start")
        self.cancel_pending(acc, "account start")
        self.start_session(acc)
        self.start_run(acc, mode, "observe" if mode == "observe" else "")
        return self.update_account(
            acc, enabled=1, mode=mode, playbook_id=("observe" if mode == "observe" else ""),
            runner_state="IDLE", last_error="")

    def pause_safety(self, acc: str, reason: str) -> dict:
        self.stop_playbook(acc, "paused_safety", reason)
        self.end_current_run(acc, "paused_safety", reason)
        self.cancel_pending(acc, str(reason))
        self.end_session(acc)
        return self.update_account(acc, runner_state="PAUSED_SAFETY",
                                   last_error=str(reason)[:500])

    def safety_resume(self, acc: str, reason: str = "manual safety ack") -> dict:
        a = self.ensure_account(acc)
        if a.get("runner_state") != "PAUSED_SAFETY":
            raise ValueError("account is not in PAUSED_SAFETY")
        if not reason.strip():
            raise ValueError("safety resume requires a reason")
        self.stop_playbook(acc, "resumed", "safety resume")
        self.cancel_pending(acc, "safety resume")
        self.start_session(acc)
        self.start_run(acc, str(a.get("mode") or "observe"),
                       str(a.get("playbook_id") or ""))
        return self.update_account(acc, runner_state="IDLE", last_error="")

    def cancel_pending(self, acc: str, reason: str = "cancelled") -> dict:
        """Invalidate pending/approved approvals and queued requests."""
        now = time.time()
        ts = _now()
        con = self._con()
        try:
            con.execute("BEGIN IMMEDIATE")
            con.execute(
                "UPDATE runner_run_steps SET result='expired', error=? "
                "WHERE result='proposed' AND approval_id IN "
                "(SELECT id FROM runner_approvals WHERE acc=? AND status IN ('pending','approved'))",
                (f"cancelled: {str(reason)[:300]}", acc))
            cur_a = con.execute(
                "UPDATE runner_approvals SET status='expired', reason=?, decided_at=? "
                "WHERE acc=? AND status IN ('pending','approved')",
                (f"cancelled: {str(reason)[:300]}", ts, acc))
            cur_r = con.execute(
                "UPDATE runner_requests SET status='cancelled', processed_at=? "
                "WHERE acc=? AND status='requested'", (ts, acc))
            con.commit()
            return {"approvals": cur_a.rowcount, "requests": cur_r.rowcount}
        except Exception:
            con.rollback()
            raise
        finally:
            con.close()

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

    def claim_request(self, rid: int, acc: str) -> bool:
        """Atomically move a request from requested -> processing."""
        con = self._con()
        try:
            con.execute("BEGIN IMMEDIATE")
            cur = con.execute(
                "UPDATE runner_requests SET status='processing' "
                "WHERE id=? AND acc=? AND status='requested'", (rid, acc))
            con.commit()
            return cur.rowcount == 1
        except Exception:
            con.rollback()
            raise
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
        if status not in ("approved", "rejected", "expired", "executing", "executed", "failed"):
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

    # ---------- runs / trace ----------
    def start_run(self, acc: str, mode: str = "observe",
                  playbook_id: str = "") -> str:
        run_id = "run-" + uuid.uuid4().hex[:12]
        ts = _now()
        con = self._con()
        try:
            con.execute("BEGIN IMMEDIATE")
            con.execute(
                "INSERT OR IGNORE INTO runner_accounts(acc,updated_at) VALUES(?,?)",
                (acc, time.time()))
            con.execute(
                "UPDATE runner_runs SET status='superseded', ended_at=?, "
                "stop_reason='new run' WHERE acc=? AND status='running'",
                (ts, acc))
            con.execute(
                "INSERT INTO runner_runs(id,acc,mode,playbook_id,started_at,"
                "last_event_at) VALUES(?,?,?,?,?,?)",
                (run_id, acc, mode, playbook_id, ts, ts))
            con.execute(
                "UPDATE runner_accounts SET run_id=?, playbook_id=?, updated_at=? "
                "WHERE acc=?", (run_id, playbook_id, time.time(), acc))
            con.commit()
            return run_id
        except Exception:
            con.rollback()
            raise
        finally:
            con.close()

    def end_current_run(self, acc: str, status: str = "stopped",
                        reason: str = "") -> str | None:
        ts = _now()
        con = self._con()
        try:
            con.execute("BEGIN IMMEDIATE")
            row = con.execute(
                "SELECT run_id FROM runner_accounts WHERE acc=?", (acc,)).fetchone()
            run_id = row["run_id"] if row and row["run_id"] else None
            if run_id:
                con.execute(
                    "UPDATE runner_runs SET status=?, ended_at=?, stop_reason=? "
                    "WHERE id=? AND status='running'",
                    (status, ts, str(reason)[:500], run_id))
            con.commit()
            return run_id
        except Exception:
            con.rollback()
            raise
        finally:
            con.close()

    def add_run_step(self, run_id: str, acc: str, action_id: str,
                     page_before: str = "", approval_id: str = "",
                     screenshot_before: str = "") -> int:
        ts = _now()
        con = self._con()
        try:
            con.execute("BEGIN IMMEDIATE")
            r = con.execute("SELECT * FROM runner_runs WHERE id=?", (run_id,)).fetchone()
            if not r:
                con.rollback()
                return 0
            row = con.execute(
                "SELECT COALESCE(MAX(step_index),0)+1 AS n FROM runner_run_steps "
                "WHERE run_id=?", (run_id,)).fetchone()
            idx = int(row["n"])
            cur = con.execute(
                "INSERT INTO runner_run_steps(run_id,acc,step_index,action_id,"
                "approval_id,page_before,result,screenshot_before,ts) "
                "VALUES(?,?,?,?,?,?,?,?,?)",
                (run_id, acc, idx, action_id, approval_id, page_before,
                 "proposed", screenshot_before, ts))
            con.execute(
                "UPDATE runner_runs SET step_count=?, last_event_at=? WHERE id=?",
                (idx, ts, run_id))
            con.commit()
            return int(cur.lastrowid)
        except Exception:
            con.rollback()
            raise
        finally:
            con.close()

    def finish_run_step(self, approval_id: str, result: str,
                        **fields) -> bool:
        allowed = {
            "page_before", "page_after", "duration_ms", "screenshot_before",
            "screenshot_after", "error", "action_id",
        }
        ts = _now()
        con = self._con()
        try:
            con.execute("BEGIN IMMEDIATE")
            r = con.execute(
                "SELECT * FROM runner_run_steps WHERE approval_id=? "
                "ORDER BY id DESC LIMIT 1", (approval_id,)).fetchone()
            if not r:
                con.rollback()
                return False
            vals = {k: fields[k] for k in fields if k in allowed}
            vals["result"] = str(result)[:40]
            sets = ", ".join(f"{k}=?" for k in vals)
            con.execute(
                f"UPDATE runner_run_steps SET {sets} WHERE id=?",
                (*vals.values(), r["id"]))
            # Count an action only once, when it leaves proposed/rejected.
            if r["result"] == "proposed" and result in ("ok", "failed", "blocked"):
                con.execute(
                    "UPDATE runner_runs SET action_count=action_count+1, "
                    "last_event_at=? WHERE id=?", (ts, r["run_id"]))
            else:
                con.execute(
                    "UPDATE runner_runs SET last_event_at=? WHERE id=?",
                    (ts, r["run_id"]))
            con.commit()
            return True
        except Exception:
            con.rollback()
            raise
        finally:
            con.close()

    def runs(self, acc: str | None = None, limit: int = 100) -> list[dict]:
        con = self._con()
        try:
            if acc:
                rows = con.execute(
                    "SELECT * FROM runner_runs WHERE acc=? ORDER BY started_at DESC LIMIT ?",
                    (acc, max(1, min(500, int(limit))))).fetchall()
            else:
                rows = con.execute(
                    "SELECT * FROM runner_runs ORDER BY started_at DESC LIMIT ?",
                    (max(1, min(500, int(limit))),)).fetchall()
            return [dict(r) for r in rows]
        finally:
            con.close()

    def run(self, run_id: str) -> dict | None:
        con = self._con()
        try:
            r = con.execute("SELECT * FROM runner_runs WHERE id=?", (run_id,)).fetchone()
            return dict(r) if r else None
        finally:
            con.close()

    def run_steps(self, run_id: str) -> list[dict]:
        con = self._con()
        try:
            return [dict(r) for r in con.execute(
                "SELECT * FROM runner_run_steps WHERE run_id=? ORDER BY step_index",
                (run_id,)).fetchall()]
        finally:
            con.close()

    def run_actions(self, run_id: str) -> list[dict]:
        con = self._con()
        try:
            return [dict(r) for r in con.execute(
                "SELECT * FROM runner_actions WHERE run_id=? ORDER BY id",
                (run_id,)).fetchall()]
        finally:
            con.close()

    def run_approvals(self, run_id: str) -> list[dict]:
        con = self._con()
        try:
            rows = [dict(r) for r in con.execute(
                "SELECT * FROM runner_approvals WHERE run_id=? ORDER BY created_at",
                (run_id,)).fetchall()]
            for d in rows:
                try:
                    d["proposal"] = json.loads(d.get("proposal_json") or "{}")
                except Exception:  # noqa: BLE001
                    d["proposal"] = {}
            return rows
        finally:
            con.close()

    # ---------- playbook state ----------
    def playbook_state(self, acc: str) -> dict | None:
        con = self._con()
        try:
            r = con.execute(
                "SELECT * FROM runner_playbook_state WHERE acc=?", (acc,)).fetchone()
            return dict(r) if r else None
        finally:
            con.close()

    def active_playbook(self, acc: str) -> dict | None:
        con = self._con()
        try:
            r = con.execute(
                "SELECT * FROM runner_playbook_state WHERE acc=? "
                "AND status IN ('running','waiting_approval')", (acc,)).fetchone()
            return dict(r) if r else None
        finally:
            con.close()

    def start_playbook(self, acc: str, playbook_id: str,
                       run_id: str = "") -> dict:
        ts = _now()
        con = self._con()
        try:
            con.execute("BEGIN IMMEDIATE")
            con.execute(
                "INSERT OR IGNORE INTO runner_accounts(acc,updated_at) VALUES(?,?)",
                (acc, time.time()))
            if not run_id:
                row = con.execute(
                    "SELECT run_id FROM runner_accounts WHERE acc=?", (acc,)).fetchone()
                run_id = str(row["run_id"] or "") if row else ""
            con.execute(
                "INSERT INTO runner_playbook_state(acc,playbook_id,run_id,step_index,"
                "status,approval_id,retries,started_at,updated_at,last_error) "
                "VALUES(?,?,?,0,'running','',0,?,?,'') "
                "ON CONFLICT(acc) DO UPDATE SET playbook_id=excluded.playbook_id,"
                "run_id=excluded.run_id,step_index=0,status='running',approval_id='',"
                "retries=0,started_at=excluded.started_at,updated_at=excluded.updated_at,"
                "last_error=''",
                (acc, playbook_id, run_id, ts, ts))
            con.execute(
                "UPDATE runner_accounts SET playbook_id=?, run_id=?, updated_at=? "
                "WHERE acc=?", (playbook_id, run_id, time.time(), acc))
            con.commit()
        except Exception:
            con.rollback()
            raise
        finally:
            con.close()
        return self.playbook_state(acc) or {}

    def update_playbook_state(self, acc: str, **fields) -> dict | None:
        allowed = {"run_id", "step_index", "status", "approval_id",
                   "retries", "last_error"}
        vals = {k: v for k, v in fields.items() if k in allowed}
        if vals:
            vals["updated_at"] = _now()
            sets = ", ".join(f"{k}=?" for k in vals)
            con = self._con()
            try:
                con.execute(
                    f"UPDATE runner_playbook_state SET {sets} WHERE acc=?",
                    (*vals.values(), acc))
                con.commit()
            finally:
                con.close()
        return self.playbook_state(acc)

    def stop_playbook(self, acc: str, status: str = "stopped",
                      reason: str = "") -> dict | None:
        con = self._con()
        try:
            con.execute(
                "UPDATE runner_playbook_state SET status=?, last_error=?, "
                "updated_at=? WHERE acc=? AND status IN ('running','waiting_approval')",
                (status, str(reason)[:500], _now(), acc))
            con.commit()
        finally:
            con.close()
        return self.playbook_state(acc)

    @staticmethod
    def _expired(expires_at: str, now: float) -> bool:
        if not expires_at:
            return False
        try:
            return datetime.fromisoformat(expires_at).timestamp() <= float(now)
        except Exception:  # noqa: BLE001
            return False

    def decide_approval_atomic(self, aid: str, acc: str, decision: str,
                               reason: str = "", now: float | None = None
                               ) -> tuple[bool, dict | None, str]:
        """Approve/reject only if still pending and not expired.

        Expiry and decision race in one SQLite write transaction. Rejecting or
        expiring moves the account out of WAITING_APPROVAL; approving leaves
        it waiting for the single Runner worker to execute.
        """
        if decision not in ("approve", "reject"):
            return False, None, "BAD_DECISION"
        now = time.time() if now is None else float(now)
        ts = _now()
        con = self._con()
        try:
            con.execute("BEGIN IMMEDIATE")
            r = con.execute("SELECT * FROM runner_approvals WHERE id=?", (aid,)).fetchone()
            if not r or r["acc"] != acc:
                con.rollback()
                return False, None, "NOT_FOUND"
            if r["status"] != "pending":
                con.rollback()
                return False, self.approval(aid), "NOT_PENDING"
            if self._expired(str(r["expires_at"] or ""), now):
                con.execute(
                    "UPDATE runner_run_steps SET result='expired', "
                    "error='approval TTL expired' WHERE approval_id=? AND result='proposed'",
                    (aid,))
                con.execute(
                    "UPDATE runner_approvals SET status='expired', reason=?, decided_at=? "
                    "WHERE id=? AND status='pending'",
                    ("approval TTL expired", ts, aid))
                con.execute(
                    "UPDATE runner_accounts SET runner_state='PAUSED_SAFETY', "
                    "last_error=?, updated_at=? WHERE acc=?",
                    ("approval TTL expired", now, acc))
                con.commit()
                return False, self.approval(aid), "EXPIRED"
            new_status = "approved" if decision == "approve" else "rejected"
            con.execute(
                "UPDATE runner_approvals SET status=?, reason=?, decided_at=? "
                "WHERE id=? AND status='pending'",
                (new_status, str(reason)[:500], ts, aid))
            if new_status == "rejected":
                con.execute(
                    "UPDATE runner_run_steps SET result='rejected', error=? "
                    "WHERE approval_id=? AND result='proposed'",
                    (str(reason)[:500] or "approval rejected", aid))
                con.execute(
                    "UPDATE runner_accounts SET runner_state='IDLE', last_error=?, "
                    "updated_at=? WHERE acc=?",
                    ("approval rejected", now, acc))
            con.commit()
            return True, self.approval(aid), ""
        except Exception:
            con.rollback()
            raise
        finally:
            con.close()

    def claim_approval(self, aid: str, now: float | None = None) -> bool:
        """Atomically move approved -> executing, re-checking TTL."""
        now = time.time() if now is None else float(now)
        ts = _now()
        con = self._con()
        try:
            con.execute("BEGIN IMMEDIATE")
            r = con.execute("SELECT * FROM runner_approvals WHERE id=?", (aid,)).fetchone()
            if not r or r["status"] != "approved":
                con.commit()
                return False
            if self._expired(str(r["expires_at"] or ""), now):
                con.execute(
                    "UPDATE runner_run_steps SET result='expired', "
                    "error='approval TTL expired' WHERE approval_id=? AND result='proposed'",
                    (aid,))
                con.execute(
                    "UPDATE runner_approvals SET status='expired', reason=?, decided_at=? "
                    "WHERE id=? AND status='approved'",
                    ("approval TTL expired", ts, aid))
                con.execute(
                    "UPDATE runner_accounts SET runner_state='PAUSED_SAFETY', "
                    "last_error=?, updated_at=? WHERE acc=?",
                    ("approval TTL expired", now, r["acc"]))
                con.commit()
                return False
            cur = con.execute(
                "UPDATE runner_approvals SET status='executing', decided_at=? "
                "WHERE id=? AND status='approved'", (ts, aid))
            con.commit()
            return cur.rowcount == 1
        except Exception:
            con.rollback()
            raise
        finally:
            con.close()

    def expire_if_due(self, aid: str, reason: str = "approval TTL expired",
                      now: float | None = None) -> bool:
        now = time.time() if now is None else float(now)
        ts = _now()
        con = self._con()
        try:
            con.execute("BEGIN IMMEDIATE")
            r = con.execute("SELECT * FROM runner_approvals WHERE id=?", (aid,)).fetchone()
            if not r or r["status"] not in ("pending", "approved"):
                con.commit()
                return False
            if not self._expired(str(r["expires_at"] or ""), now):
                con.commit()
                return False
            con.execute(
                "UPDATE runner_run_steps SET result='expired', error=? "
                "WHERE approval_id=? AND result='proposed'", (reason, aid))
            con.execute(
                "UPDATE runner_approvals SET status='expired', reason=?, decided_at=? "
                "WHERE id=? AND status IN ('pending','approved')",
                (reason, ts, aid))
            con.execute(
                "UPDATE runner_accounts SET runner_state='PAUSED_SAFETY', "
                "last_error=?, updated_at=? WHERE acc=?",
                (reason, now, r["acc"]))
            con.commit()
            return True
        except Exception:
            con.rollback()
            raise
        finally:
            con.close()

    def recover_interrupted(self) -> dict:
        """Fail closed after a Runner crash.

        Executing approvals may or may not have reached the device, so they
        become failed and their accounts require manual safety resume.
        Processing requests never tapped; they are cancelled.
        """
        now = time.time()
        ts = _now()
        con = self._con()
        try:
            con.execute("BEGIN IMMEDIATE")
            executing = con.execute(
                "SELECT id, acc FROM runner_approvals WHERE status='executing'").fetchall()
            requests = con.execute(
                "SELECT id, acc FROM runner_requests WHERE status='processing'").fetchall()
            for r in executing:
                con.execute(
                    "UPDATE runner_run_steps SET result='failed', error=? "
                    "WHERE approval_id=? AND result='proposed'",
                    ("runner restarted during execution", r["id"]))
                con.execute(
                    "UPDATE runner_approvals SET status='failed', reason=?, decided_at=? "
                    "WHERE id=? AND status='executing'",
                    ("runner restarted during execution", ts, r["id"]))
                con.execute(
                    "UPDATE runner_accounts SET runner_state='PAUSED_SAFETY', "
                    "last_error=?, updated_at=? WHERE acc=?",
                    ("runner restarted during execution", now, r["acc"]))
                con.execute(
                    "INSERT INTO runner_events(ts,acc,type,data,origin) VALUES(?,?,?,?,?)",
                    (ts, r["acc"], "runner.safety_paused",
                     json.dumps({"reason": "runner restarted during execution",
                                 "approval_id": r["id"]}, ensure_ascii=False),
                     "runner"))
            for r in requests:
                con.execute(
                    "UPDATE runner_requests SET status='cancelled', processed_at=? "
                    "WHERE id=? AND status='processing'",
                    (ts, r["id"]))
                con.execute(
                    "INSERT INTO runner_events(ts,acc,type,data,origin) VALUES(?,?,?,?,?)",
                    (ts, r["acc"], "runner.action.cancelled",
                     json.dumps({"request_id": r["id"],
                                 "reason": "runner restarted during request"},
                                ensure_ascii=False),
                     "runner"))
            runs = con.execute(
                "SELECT id FROM runner_runs WHERE status='running'").fetchall()
            for r in runs:
                con.execute(
                    "UPDATE runner_runs SET status='aborted', ended_at=?, "
                    "stop_reason=? WHERE id=? AND status='running'",
                    (ts, "runner restarted", r["id"]))
            playbooks = con.execute(
                "SELECT acc,playbook_id FROM runner_playbook_state "
                "WHERE status IN ('running','waiting_approval')").fetchall()
            for r in playbooks:
                con.execute(
                    "UPDATE runner_playbook_state SET status='paused', "
                    "last_error=?, updated_at=? WHERE acc=?",
                    ("runner restarted", ts, r["acc"]))
                con.execute(
                    "UPDATE runner_accounts SET runner_state='PAUSED_SAFETY', "
                    "last_error=?, updated_at=? WHERE acc=?",
                    ("playbook interrupted by runner restart", now, r["acc"]))
                con.execute(
                    "INSERT INTO runner_events(ts,acc,type,data,origin) VALUES(?,?,?,?,?)",
                    (ts, r["acc"], "runner.safety_paused",
                     json.dumps({"reason": "playbook interrupted by runner restart",
                                 "playbook_id": r["playbook_id"]}, ensure_ascii=False),
                     "runner"))
            con.commit()
            return {"executing_approvals": len(executing),
                    "processing_requests": len(requests),
                    "running_runs": len(runs),
                    "active_playbooks": len(playbooks)}
        except Exception:
            con.rollback()
            raise
        finally:
            con.close()

    # ---------- quotas / limits ----------
    def _usage(self, con: sqlite3.Connection, acc: str) -> dict:
        con.execute(
            "INSERT OR IGNORE INTO runner_usage(acc) VALUES(?)", (acc,))
        r = con.execute("SELECT * FROM runner_usage WHERE acc=?", (acc,)).fetchone()
        return dict(r) if r else {}

    @staticmethod
    def _day(now: float) -> str:
        return datetime.fromtimestamp(now).strftime("%Y-%m-%d")

    def start_session(self, acc: str, now: float | None = None) -> dict:
        now = time.time() if now is None else float(now)
        day = self._day(now)
        con = self._con()
        try:
            u = self._usage(con, acc)
            day_actions = u["day_actions"] if u["day"] == day else 0
            active_seconds = u["active_seconds"] if u["day"] == day else 0.0
            con.execute(
                "UPDATE runner_usage SET day=?,day_actions=?,active_seconds=?,"
                "session_actions=0,session_started_at=?,last_tick_at=? WHERE acc=?",
                (day, day_actions, active_seconds, now, now, acc))
            con.commit()
        finally:
            con.close()
        return self.usage(acc) or {}

    def end_session(self, acc: str, now: float | None = None) -> dict:
        now = time.time() if now is None else float(now)
        self.touch_usage(acc, now)
        con = self._con()
        try:
            self._usage(con, acc)
            con.execute(
                "UPDATE runner_usage SET session_started_at=0,last_tick_at=0 WHERE acc=?",
                (acc,))
            con.commit()
        finally:
            con.close()
        return self.usage(acc) or {}

    def touch_usage(self, acc: str, now: float | None = None) -> dict:
        now = time.time() if now is None else float(now)
        day = self._day(now)
        con = self._con()
        try:
            u = self._usage(con, acc)
            day_actions = u["day_actions"] if u["day"] == day else 0
            active = u["active_seconds"] if u["day"] == day else 0.0
            last = float(u.get("last_tick_at") or 0)
            if last > 0:
                # Conservative cap: a long gap (e.g. sleep/pause) cannot add
                # unlimited active time, but still counts up to 60s.
                active += max(0.0, min(60.0, now - last))
            con.execute(
                "UPDATE runner_usage SET day=?,day_actions=?,active_seconds=?,"
                "last_tick_at=? WHERE acc=?",
                (day, day_actions, active, now, acc))
            con.commit()
        finally:
            con.close()
        return self.usage(acc) or {}

    def usage(self, acc: str) -> dict | None:
        con = self._con()
        try:
            self._usage(con, acc)
            r = con.execute("SELECT * FROM runner_usage WHERE acc=?", (acc,)).fetchone()
            return dict(r) if r else None
        finally:
            con.close()

    def _action_check(self, u: dict, target: str, now: float) -> tuple[bool, str]:
        day = self._day(now)
        if u.get("day") != day:
            u["day"] = day
            u["day_actions"] = 0
            u["active_seconds"] = 0.0
        if int(u.get("day_actions") or 0) >= settings.DAILY_ACTIONS_MAX:
            return False, f"daily action limit {settings.DAILY_ACTIONS_MAX}"
        if int(u.get("session_actions") or 0) >= settings.SESSION_ACTIONS_MAX:
            return False, f"session action limit {settings.SESSION_ACTIONS_MAX}"
        started = float(u.get("session_started_at") or 0)
        if started and now - started > settings.SESSION_MAX_MINUTES * 60:
            return False, f"session duration limit {settings.SESSION_MAX_MINUTES}m"
        if float(u.get("active_seconds") or 0) > settings.DAILY_ACTIVE_MAX_MINUTES * 60:
            return False, f"daily active limit {settings.DAILY_ACTIVE_MAX_MINUTES}m"
        bucket = int(now // 60)
        if int(u.get("minute_bucket") or 0) == bucket:
            if int(u.get("minute_count") or 0) >= settings.MAX_ACTIONS_PER_MIN:
                return False, f"per-minute action limit {settings.MAX_ACTIONS_PER_MIN}"
        last = float(u.get("last_action_at") or 0)
        if last and now - last < settings.MIN_ACTION_INTERVAL_S:
            return False, f"minimum action interval {settings.MIN_ACTION_INTERVAL_S}s"
        if (last and u.get("last_target") == target
                and now - last < settings.SAME_TARGET_COOLDOWN_S):
            return False, f"same target cooldown {settings.SAME_TARGET_COOLDOWN_S}s"
        return True, ""

    def action_allowed(self, acc: str, target: str, now: float | None = None) -> tuple[bool, str]:
        now = time.time() if now is None else float(now)
        con = self._con()
        try:
            con.execute("BEGIN IMMEDIATE")
            u = self._usage(con, acc)
            ok, reason = self._action_check(dict(u), target, now)
            con.commit()
            return ok, reason
        except Exception:
            con.rollback()
            raise
        finally:
            con.close()

    def consume_action(self, acc: str, target: str, now: float | None = None) -> tuple[bool, str]:
        now = time.time() if now is None else float(now)
        con = self._con()
        try:
            # Check and decrement quota in one write transaction so two
            # concurrent approvals cannot both consume the last slot.
            con.execute("BEGIN IMMEDIATE")
            u = self._usage(con, acc)
            ok, reason = self._action_check(u, target, now)
            if not ok:
                con.commit()
                return False, reason
            bucket = int(now // 60)
            minute_count = int(u.get("minute_count") or 0) + 1
            if u.get("minute_bucket") != bucket:
                minute_count = 1
            day = self._day(now)
            con.execute(
                "UPDATE runner_usage SET minute_bucket=?,minute_count=?,"
                "last_action_at=?,last_target=?,day=?,day_actions=?,"
                "session_actions=? WHERE acc=?",
                (bucket, minute_count, now, target, day,
                 int(u.get("day_actions") or 0) + 1,
                 int(u.get("session_actions") or 0) + 1, acc))
            con.commit()
            return True, ""
        except Exception:
            con.rollback()
            raise
        finally:
            con.close()
