"""gateway/engine/tap.py — tail NDJSON，入 SQLite 并广播。

替代 main.py 里的 mock_event_loop。契约 §1：gateway 只校验 seq 不重排。
"""
from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path


def read_new_lines(path: Path, offset: int):
    """读 path 中 offset 之后的新行，返回 (lines, new_offset)。"""
    try:
        size = path.stat().st_size
    except OSError:
        return [], offset
    if size < offset:      # 文件被截断/重建
        offset = 0
    if size == offset:
        return [], offset
    out = []
    with path.open("r", encoding="utf-8", errors="replace") as f:
        f.seek(offset)
        for line in f:
            line = line.strip()
            if line:
                out.append(line)
        offset = f.tell()
    return out, offset


def discover(event_root: Path):
    """返回 {account: [ndjson 文件路径...]}"""
    found = {}
    if not event_root.exists():
        return found
    for acc_dir in event_root.iterdir():
        if not acc_dir.is_dir():
            continue
        files = sorted(acc_dir.glob("*.ndjson"))
        if files:
            found[acc_dir.name] = files
    return found


async def tail_loop(event_root: Path, on_event, interval: float = 0.5):
    """轮询 event_root 下的所有 *.ndjson（每进程一个文件），增量读取。

    on_event(evt) 为协程回调。
    """
    offsets: dict[str, int] = {}
    while True:
        try:
            for acc, files in discover(event_root).items():
                for p in files:
                    key = str(p)
                    off = offsets.get(key, 0)
                    lines, off = read_new_lines(p, off)
                    offsets[key] = off
                    for raw in lines:
                        try:
                            evt = json.loads(raw)
                        except Exception:
                            continue
                        # 以「文件偏移」去重，而不是全局 seq：
                        # tap 的 seq 从 0 起算，与 DB 里历史数据（mock/旧 run）无关。
                        await on_event(evt.get("acc") or acc, evt)
        except Exception:
            pass
        await asyncio.sleep(interval)
