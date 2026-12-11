"""事件留存：给 NDJSON 和 SQLite 一个上限。

## 为什么要这个模块

TASKS.md 风险表承诺「NDJSON 按天分文件 **+ 14 天清理**」。
前半段 tap 做了（emitter._rotate 按天+按进程轮转），后半段一直没实现 ——
长期挂着几个账号，事件文件和 cockpit.db 只会单向增长。

## 为什么默认 30 天，不是承诺的 14 天

`attribution.LOOKBACK_DAYS = 30`（处方第 4 个动作「上次这样修好了」看 30 天历史）。
14 天清理会**静默缩短归因窗口**：用户只会觉得"归因按钮怎么不出现了"，
却查不出原因。宁可多留 16 天，也不让功能悄悄退化。
可用 `OAS_RETENTION_DAYS` 调小（但别小于 30，否则归因样本会失真）。

## 安全约束（每一条都有对应测试）

1. **只删 `*.ndjson`**。emitter 的 seq 计数器在 `<acc>/seq`，
   删了会让 seq 从 0 重来，与 DB 的 `PRIMARY KEY(acc,seq)` 撞车并**静默覆盖历史**。
   同理 `.seq.lock` 也不能碰。
2. **按 mtime 判断，不解析文件名里的日期**（文件名是 tap 轮转用的，可能被手工改）。
3. **每个账号至少保留最新的一个文件**，避免把 seq 推断的来源清空
   （`emitter._scan_max_seq` 在 seq 文件丢失时会扫描目录）。
4. DB 用 `substr(ts,1,10)` 比较日期前缀 —— 兼容 `Z` 与 `+08:00` 两种 ISO 后缀。
   时区差异带来的最多 1 天误差，在 30 天窗口里可以忽略。
"""
from __future__ import annotations

import asyncio
import sqlite3
from datetime import datetime, timedelta
from pathlib import Path

DEFAULT_RETENTION_DAYS = 30


def cutoff_date(days: int, now: datetime | None = None) -> str:
    """返回 `YYYY-MM-DD` 截止日；早于该日的事件可清理。"""
    n = now or datetime.now().astimezone()
    return (n - timedelta(days=days)).date().isoformat()


def _mtime(p: Path) -> float:
    try:
        return p.stat().st_mtime
    except OSError:
        return 0.0


def prune_ndjson(root: Path, days: int, now: datetime | None = None) -> list[Path]:
    """删除 `root/<acc>/*.ndjson` 中 mtime 早于截止日的文件。

    返回被删除的路径列表（方便调用方清理 tail 的 offset 缓存）。
    `root` 不存在时直接返回空列表。
    """
    if not root.exists():
        return []
    n = now or datetime.now().astimezone()
    cutoff_ts = (n - timedelta(days=days)).timestamp()

    deleted: list[Path] = []
    for acc_dir in sorted(p for p in root.iterdir() if p.is_dir()):
        files = sorted(acc_dir.glob("*.ndjson"), key=_mtime, reverse=True)
        if not files:
            # 账号目录空了也删掉，避免留下无数空目录（里面有 seq 就删不掉，正常）
            try:
                acc_dir.rmdir()
            except OSError:
                pass
            continue

        # files[0] 永远保留：约束 3
        for p in files[1:]:
            if _mtime(p) < cutoff_ts:
                try:
                    p.unlink()
                    deleted.append(p)
                except OSError:
                    pass
    return deleted


def prune_db(con: sqlite3.Connection, days: int, now: datetime | None = None) -> int:
    """删除 `events` 表中日期早于截止日的行，返回删除条数。

    注意：SQLite 删行不会立刻缩小文件，但页会被后续写入复用 ——
    这正是「有上限」的含义，不需要 VACUUM（VACUUM 会锁全库，代价太大）。
    """
    cur = con.execute(
        "DELETE FROM events WHERE substr(ts,1,10) < ?", (cutoff_date(days, now),)
    )
    con.commit()
    return cur.rowcount


def run_retention(roots: list[Path], db_path: Path, days: int,
                  now: datetime | None = None) -> dict[str, int]:
    """跑一次清理，返回各部分的计数（用于日志）。"""
    deleted = 0
    for root in roots:
        deleted += len(prune_ndjson(root, days, now))

    rows = 0
    try:
        con = sqlite3.connect(db_path, timeout=5)
        try:
            rows = prune_db(con, days, now)
        finally:
            con.close()
    except sqlite3.Error:
        pass  # DB 还没建好时静默跳过，下一轮再试
    return {"ndjson_files": deleted, "db_rows": rows}


async def retention_loop(roots: list[Path], db_path: Path, days: int,
                         interval_hours: float = 6.0) -> None:
    """启动后延迟跑一次，之后每 6 小时跑一次。只在真的删了东西时打日志。"""
    # 首次扫描 1.4G NDJSON 是 CPU/GIL 密集的；即使放到线程里，也会和事件循环
    # 抢 GIL。先让 uvicorn 完成 startup、health 可用，再开始清理。
    await asyncio.sleep(120)
    while True:
        try:
            # 不能同步跑：启动时第一次扫描 1.4G NDJSON + 11 万行 DB 会
            # 阻塞事件循环，uvicorn 迟迟不完成 startup，health 永远 000。
            import asyncio as _asyncio
            summary = await _asyncio.to_thread(run_retention, roots, db_path, days)
            if any(summary.values()):
                print(f"[retention] 清理完成 {summary}", flush=True)
        except Exception as e:  # noqa: BLE001
            # 清理失败绝不能拖垮 gateway
            print(f"[retention] 出错（已忽略）：{e}", flush=True)
        await asyncio.sleep(interval_hours * 3600)
