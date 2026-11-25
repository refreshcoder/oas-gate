"""OAS 日志文件读取器：解析 `ts | file:line | LEVEL | message` 并合并续行。

真实日志里 6.9 万行没有时间戳前缀，分两类：

1. **续行**——OAS 把长消息按 width 折行（如 `module_path: ...` 后面单独一行 `script_task`）。
   必须拼回上一条，否则碎片会当成独立消息污染事件流。
2. **横幅块**——任务分隔装饰，形如：
       ═══════════════════════════════════════════════
       ──────────────────── START ────────────────────
       ═══════════════════════════════════════════════
   它属于**下一个**记录的分隔，不是上一条消息的续行。必须整块丢弃；
   否则会得到 `Error: 0 ────── START ───` 这种被污染的文本。

用法：
    from oas_tap.parsers.reader import iter_records
    for ts, fname, lineno, level, msg in iter_records(path):
        ...
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Iterator

_HEAD = re.compile(
    r"^(?P<ts>\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}\.\d{3})\s*\|\s*"
    r"(?P<file>[\w\.]+):(?P<line>\d+)\s*\|\s*"
    r"(?P<level>[A-Z]+)\s*\|\s?(?P<msg>.*)$"
)

# 纯装饰线：═══ / ─── / ==== / ---
_DECOR = re.compile(r"[═─—=\-]{6,}")


def iter_records(path: str | Path) -> Iterator[tuple[str, str, int, str, str]]:
    """逐条产出 (ts, filename, lineno, level, message)，续行已合并、横幅已剔除。"""
    head: tuple[str, str, int, str] | None = None
    pending: list[str] = []
    in_banner = False

    def flush():
        nonlocal head, pending
        if head is not None:
            yield (*head, " ".join(pending).strip())
        head, pending = None, []

    with Path(path).open(encoding="utf-8", errors="replace") as f:
        for raw in f:
            line = raw.rstrip("\n")
            m = _HEAD.match(line)
            if m:
                # 新记录开始：结束上一条
                yield from flush()
                in_banner = False
                head = (m["ts"], m["file"], int(m["line"]), m["level"])
                pending = [m["msg"].rstrip()]
                continue

            stripped = line.strip()
            if not stripped:
                continue
            if head is None and not in_banner:
                continue  # 首个记录之前的孤立行

            if _DECOR.search(stripped) and len(_DECOR.sub("", stripped).strip()) <= 12:
                # 横幅行：结束当前记录，进入/保持横幅态
                yield from flush()
                in_banner = True
                continue

            if in_banner:
                # 横幅中间的标题行（START / TASK NAME），丢弃
                if len(stripped) <= 60 and not _HEAD.match(stripped):
                    continue
                in_banner = False

            if head is None:
                continue  # 无归属的续行，丢弃
            pending.append(stripped)

        yield from flush()
