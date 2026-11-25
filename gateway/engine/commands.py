"""写命令的领域逻辑（M1）：启动/停止、处方动作。

契约要点（reference/event-contract.md §5/§6）：
- 一律 **202 + 回执**，绝不返回"最终状态"；前端等 `state.changed` 落地。
- 启动/停止用 `Idempotency-Key`，服务端保留 60s，重复请求返回同一 run_id。
- 处方动作：同一 span 的重试动作 10s 内去重。
"""
from __future__ import annotations

import time
import uuid
from dataclasses import dataclass, field

IDEMPOTENCY_TTL = 60.0
ACTION_DEDUP_TTL = 10.0


@dataclass
class IdempotencyStore:
    """key -> (run_id, ts)。线程/协程安全性由调用方保证（单事件循环）。"""
    ttl: float = IDEMPOTENCY_TTL
    _data: dict[str, tuple[str, float]] = field(default_factory=dict)

    def _purge(self, now: float):
        dead = [k for k, (_, ts) in self._data.items() if now - ts > self.ttl]
        for k in dead:
            del self._data[k]

    def get_or_create(self, key: str | None, make=lambda: f"r-{uuid.uuid4().hex[:4]}") -> tuple[str, bool]:
        """返回 (run_id, 是否新创建)。无 key 时总是新建。"""
        now = time.monotonic()
        self._purge(now)
        if not key:
            return make(), True
        hit = self._data.get(key)
        if hit:
            return hit[0], False
        rid = make()
        self._data[key] = (rid, now)
        return rid, True


@dataclass
class ActionDeduper:
    ttl: float = ACTION_DEDUP_TTL
    _seen: dict[str, float] = field(default_factory=dict)

    def seen(self, span: str, act: str) -> bool:
        """True 表示重复（应忽略）。"""
        now = time.monotonic()
        dead = [k for k, ts in self._seen.items() if now - ts > self.ttl]
        for k in dead:
            del self._seen[k]
        key = f"{span}:{act}"
        if key in self._seen:
            return True
        self._seen[key] = now
        return False


class CommandError(Exception):
    def __init__(self, status: int, code: str, message: str, hint: str = ""):
        self.status, self.code, self.message, self.hint = status, code, message, hint
