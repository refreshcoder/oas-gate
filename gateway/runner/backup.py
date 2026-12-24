"""SQLite online backup for Runner data.

Uses sqlite3's backup API so WAL writes do not corrupt the copy.
"""
from __future__ import annotations

import argparse
import json
import sqlite3
import time
from datetime import datetime
from pathlib import Path


def backup_db(db_path: str | Path, out_dir: str | Path, keep: int = 7,
              now: float | None = None) -> dict:
    src = Path(db_path)
    if not src.is_file():
        raise FileNotFoundError(str(src))
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    ts = time.time() if now is None else float(now)
    stamp = datetime.fromtimestamp(ts).strftime("%Y%m%d-%H%M%S")
    dst = out / f"runner-{stamp}.db"
    n = 1
    while dst.exists():
        n += 1
        dst = out / f"runner-{stamp}-{n}.db"
    s = sqlite3.connect(str(src), timeout=5)
    d = sqlite3.connect(str(dst))
    try:
        s.execute("PRAGMA busy_timeout=5000")
        s.backup(d)
        check = d.execute("PRAGMA integrity_check").fetchone()
        if not check or str(check[0]) != "ok":
            raise RuntimeError(f"backup integrity check failed: {check}")
    except Exception:
        d.close()
        s.close()
        try:
            dst.unlink()
        except OSError:
            pass
        raise
    d.close()
    s.close()
    backups = sorted(out.glob("runner-*.db"), key=lambda p: p.stat().st_mtime, reverse=True)
    removed = []
    for old in backups[max(1, int(keep)):]:
        try:
            old.unlink()
            removed.append(str(old))
        except OSError:
            pass
    return {"path": str(dst), "bytes": dst.stat().st_size,
            "removed": removed, "integrity": "ok"}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default="/data/cockpit.db")
    ap.add_argument("--out-dir", default="/data/backups")
    ap.add_argument("--keep", type=int, default=7)
    args = ap.parse_args()
    print(json.dumps(backup_db(args.db, args.out_dir, args.keep), ensure_ascii=False))


if __name__ == "__main__":
    main()
