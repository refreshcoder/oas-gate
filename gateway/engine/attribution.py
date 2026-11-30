"""错误处置的历史归因：「上次这个错，点哪个动作修好了」。

## 为什么需要

UI-SPEC §10 留白里写着：把同一 `code` 的历史处理方式作为处方第 4 个动作。
用户看到「模拟器未响应」时，真正想知道的是"上次我是怎么解决的"。

## 判定标准（关键）

`action.result.ok` **不等于**故障解决 —— 它只表示动作被执行了。
（例如 `resume` 启动了进程，但进程 30 秒后又崩了。）

所以判定"这次处置有效"要满足两条：

1. 该动作的 `action.result.ok == True`
2. 动作之后**同一错误码不再出现**（窗口内）

第 2 条用"此后 N 分钟内没有同 code 的 error 事件"来近似。
这是启发式，但比单看 ok 靠谱得多。

## 样本不足怎么办

`tried < MIN_SAMPLES` 时**返回 None**，前端不显示按钮。
显示「0/0 次」比不显示更糟——用户会以为这个功能坏了。
"""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timedelta

from engine.store import DB

# 少于这么多次尝试就不给建议（样本太少，归因不可靠）
MIN_SAMPLES = 3
# 动作之后多久内没再出同码错误，算"修好了"
RESOLVE_WINDOW_MIN = 30
# 只看最近多少天
LOOKBACK_DAYS = 30


def _ts(s: str | None) -> datetime | None:
    try:
        return datetime.fromisoformat(str(s).replace("Z", "+00:00"))
    except Exception:
        return None


def action_history(acc: str, code: str, *,
                   days: int = LOOKBACK_DAYS) -> dict:
    """统计该账号该错误码下，各动作的成功率。

    返回 {"best": {...} | None, "stats": {action: {tried, resolved}}}
    """
    since = (datetime.now().astimezone() - timedelta(days=days)).isoformat()
    con = sqlite3.connect(DB)
    con.row_factory = sqlite3.Row
    rows = con.execute(
        "SELECT seq, ts, type, payload FROM events "
        "WHERE acc=? AND ts >= ? AND type IN ('error','action.result') "
        "ORDER BY seq",
        (acc, since),
    ).fetchall()
    con.close()

    # 先把所有 error 的时间点按 code 收集，便于判断"动作后是否复发"
    errors: list[tuple[int, str, datetime]] = []
    for r in rows:
        if r["type"] != "error":
            continue
        d = json.loads(r["payload"]).get("data") or {}
        t = _ts(r["ts"])
        if t:
            errors.append((r["seq"], str(d.get("code") or "UNKNOWN"), t))

    stats: dict[str, dict[str, int]] = {}
    for r in rows:
        if r["type"] != "action.result":
            continue
        d = json.loads(r["payload"]).get("data") or {}
        act = d.get("action")
        if not act:
            continue
        # start/stop 是用户手动操作，不参与"错误处置"归因
        if act in ("start", "stop"):
            continue

        e = stats.setdefault(act, {"tried": 0, "resolved": 0})
        e["tried"] += 1

        if not d.get("ok"):
            continue
        at = _ts(r["ts"])
        if not at:
            continue
        # 该动作之后 RESOLVE_WINDOW 分钟内，同一 code 是否又出现
        deadline = at + timedelta(minutes=RESOLVE_WINDOW_MIN)
        recurred = any(
            c == code and at < t <= deadline
            for _seq, c, t in errors
        )
        if not recurred:
            e["resolved"] += 1

    best = None
    for act, e in stats.items():
        if e["tried"] < MIN_SAMPLES:
            continue
        rate = e["resolved"] / e["tried"]
        if best is None or rate > best["rate"]:
            best = {
                "action": act,
                "tried": e["tried"],
                "resolved": e["resolved"],
                "rate": round(rate, 3),
            }

    return {"best": best, "stats": stats}


def suggestion_text(acc: str, code: str) -> str | None:
    """给处方卡片第 4 个动作的文案。样本不足返回 None。"""
    hist = action_history(acc, code)
    best = hist["best"]
    if not best:
        return None
    from engine.actions import ACTION_LABELS
    verb = ACTION_LABELS.get(best["action"], best["action"])
    return f"上次「{verb}」修好了（{best['resolved']}/{best['tried']} 次）"
