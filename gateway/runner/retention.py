"""Retention cleanup for Runner screenshots and SQLite trace rows.

Order matters: screenshots are deleted first, then DB rows, so a crash cannot
leave a live DB row pointing at a file that was just deleted.
"""
from __future__ import annotations

import os
import sqlite3
import time
from datetime import datetime
from pathlib import Path

from . import settings
from .store import RunnerStore


def _iso(cutoff: float) -> str:
    return datetime.fromtimestamp(cutoff).astimezone().isoformat(timespec="milliseconds")


def cleanup(store: RunnerStore, shot_root: str | Path | None = None,
            *, now: float | None = None,
            shot_days: int | None = None,
            event_days: int | None = None,
            action_days: int | None = None,
            run_days: int | None = None) -> dict:
    now = time.time() if now is None else float(now)
    shot_days = settings.SHOT_RETENTION_DAYS if shot_days is None else int(shot_days)
    event_days = settings.EVENT_RETENTION_DAYS if event_days is None else int(event_days)
    action_days = settings.ACTION_RETENTION_DAYS if action_days is None else int(action_days)
    run_days = settings.RUN_RETENTION_DAYS if run_days is None else int(run_days)
    root = Path(shot_root or os.environ.get("RUNNER_SHOT_ROOT") or "/tmp/oas-runner-shots").resolve()
    shot_cutoff = now - max(0, shot_days) * 86400
    event_cutoff = now - max(0, event_days) * 86400
    action_cutoff = now - max(0, action_days) * 86400
    run_cutoff = now - max(0, run_days) * 86400

    shot_cutoff_iso = _iso(shot_cutoff)
    recent: set[str] = set()
    con = sqlite3.connect(store.db_path, timeout=5)
    con.row_factory = sqlite3.Row
    try:
        con.execute("PRAGMA busy_timeout=5000")
        # Screenshots referenced by recent rows must never be removed.
        for table, cols, tcol in (
            ("runner_actions", ("screenshot_before", "screenshot_after"), "ts"),
            ("runner_run_steps", ("screenshot_before", "screenshot_after"), "ts"),
        ):
            for row in con.execute(
                    f"SELECT {','.join(cols)} FROM {table} WHERE {tcol} >= ?",
                    (shot_cutoff_iso,)).fetchall():
                for c in cols:
                    v = row[c]
                    if v:
                        recent.add(str(Path(str(v)).resolve()))
        for row in con.execute(
                "SELECT proposal_json FROM runner_approvals WHERE created_at >= ?",
                (shot_cutoff_iso,)).fetchall():
            try:
                import json
                p = json.loads(row["proposal_json"] or "{}")
                for k in ("screenshot_before", "screenshot_after"):
                    if p.get(k):
                        recent.add(str(Path(str(p[k])).resolve()))
            except Exception:  # noqa: BLE001
                pass
    finally:
        con.close()

    deleted_shots = 0
    if root.is_dir():
        for p in sorted(root.rglob("*"), reverse=True):
            if not p.is_file():
                continue
            try:
                if p.stat().st_mtime >= shot_cutoff:
                    continue
                resolved = str(p.resolve())
                if resolved in recent:
                    continue
                p.unlink()
                deleted_shots += 1
            except FileNotFoundError:
                continue
        for d in sorted((x for x in root.rglob("*") if x.is_dir()), reverse=True):
            try:
                d.rmdir()
            except OSError:
                pass

    del_event = _iso(event_cutoff)
    del_action = _iso(action_cutoff)
    del_run = _iso(run_cutoff)
    con = sqlite3.connect(store.db_path, timeout=5)
    try:
        con.execute("PRAGMA busy_timeout=5000")
        con.execute("BEGIN IMMEDIATE")
        counts = {
            "events": con.execute(
                "DELETE FROM runner_events WHERE ts < ?", (del_event,)).rowcount,
            "actions": con.execute(
                "DELETE FROM runner_actions WHERE ts < ?", (del_action,)).rowcount,
            "approvals": con.execute(
                "DELETE FROM runner_approvals WHERE created_at < ?", (del_action,)).rowcount,
            "requests": con.execute(
                "DELETE FROM runner_requests WHERE created_at < ?", (del_action,)).rowcount,
            "steps": con.execute(
                "DELETE FROM runner_run_steps WHERE ts < ?", (del_run,)).rowcount,
            "runs": con.execute(
                "DELETE FROM runner_runs WHERE started_at < ?", (del_run,)).rowcount,
        }
        con.commit()
    except Exception:
        con.rollback()
        raise
    finally:
        con.close()
    counts["screenshots"] = deleted_shots
    return counts


async def retention_loop(store: RunnerStore, shot_root: str | Path | None = None,
                         interval_s: float | None = None) -> None:
    import asyncio

    interval = float(settings.RETENTION_INTERVAL_S if interval_s is None else interval_s)
    interval = max(30.0, interval)
    while True:
        try:
            res = cleanup(store, shot_root)
            if any(res.values()):
                store.add_event("__service__", "runner.retention.cleaned", res)
        except Exception as e:  # noqa: BLE001
            try:
                store.add_event("__service__", "runner.retention.failed",
                                {"error": f"{type(e).__name__}: {e}"})
            except Exception:  # noqa: BLE001
                pass
        await asyncio.sleep(interval)


if __name__ == "__main__":
    from engine.store import DB

    print(cleanup(RunnerStore(DB)))
