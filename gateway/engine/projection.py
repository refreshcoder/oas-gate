"""账号投影：把「服务端算好的展示数据」从 main.py 里独立出来。

## 为什么抽出来

`main.py` 曾长期把路由、全局状态、投影计算混在一个 1100+ 行的文件里。
本轮之前因为一次字符串替换，把 `list_accounts` 到某个锚点之间的整段函数
**全删了**（包括刚加的投影函数），靠重启才抓回来。

这几个函数都是**纯计算**：给输入就算输出，不碰 `ACCOUNTS`/`SEQ`/`RUNTIME`
这些全局可变状态。抽出来后：

- 可以独立测试，不必 import main（不必起 FastAPI app / 建 DB）
- 下次编辑路由时不会误删一大块展示逻辑
- WS snapshot 与 REST 仍然共用同一个 `snapshot_account`，字段不会漂移

## 依赖注入

`rt`（`_project(aid)` 的结果）和 `seq` 由调用方传入 —— 这样本模块
不需要知道 gateway 的全局状态长什么样。main.py 里保留一个薄包装负责取这两个值。
"""
from __future__ import annotations

from datetime import datetime

from datetime import datetime, timedelta, timezone

from engine import attribution, issue_text
from engine import i18n as _i18n
from engine.history import daily_stats


def project_schedule(d: dict, now=None) -> list[dict]:
    """OAS 的 get_schedule_data() -> 前端时间轴需要的 [{task,s,st,day,next_run}]。

    OAS 原结构（module/config/config.py:244）：
        {running: {name,next_run}|{}, pending: [{name,next_run}], waiting: [...]}

    ## 两个曾经的真实 bug（都在这里修）

    1. **day 被冻结**。`day`（今天/明日）曾只在 `schedule.changed` 事件到达时算一次，
       然后连同结果一起缓存进 `rt["schedule"]`。但 tap 按「调度指纹」去重，
       调度不变就不发新事件 —— 于是晚上启动 gateway、任务标签全是「明日」，
       第二天下午再看还是「明日」，与 OASX 明显不一致。
       修法：`day` 只在**投影时**按当前时间算，绝不缓存。

    2. **排序只比 HH:MM**。`sort(key=lambda b: b["s"])` 让「明天 09:00」排在
       「今天 15:00」前面，时间轴顺序错乱。修法：按完整 next_run 时间排序。

    OAS 只给起始时刻（next_run），**不提供时长**，所以不伪造结束时间。
    """
    from datetime import datetime as _dt

    now = now or _dt.now()
    out = []

    def add(item, status):
        if not item or not isinstance(item, dict):
            return
        name = item.get("name")
        nr = item.get("next_run")
        if not name:
            return
        try:
            t = _dt.fromisoformat(str(nr))
        except Exception:
            return
        delta_days = (t.date() - now.date()).days
        if delta_days == 0:
            day = "今天"
        elif delta_days == 1:
            day = "明日"
        elif delta_days == -1:
            day = "昨日"
        else:
            day = t.strftime("%m-%d")
        out.append({
            "task": name,
            "label": _i18n.tr_text(name),
            "s": f"{t.hour:02d}:{t.minute:02d}",
            "st": status,
            "day": day,
            "next_run": str(nr),
            # 排序键不发给前端（前端只用 s/day）；保留在服务端内部用
            "_t": t,
        })

    add(d.get("running"), "running")
    for p in d.get("pending") or []:
        add(p, "planned")
    for w in d.get("waiting") or []:
        add(w, "waiting")

    # 按**完整时刻**排序，而不是只比 HH:MM（后者会把明天的排到今天前面）
    out.sort(key=lambda b: b["_t"])
    for b in out:
        b.pop("_t", None)
    return out


def rel_time(iso: str | None) -> str:
    """把 ISO 时间转成「· 3 分钟前」。解析失败或未来时间返回空串。"""
    if not iso:
        return ""
    try:
        t = datetime.fromisoformat(str(iso).replace("Z", "+00:00"))
        if t.tzinfo is None:
            t = t.replace(tzinfo=timezone.utc)
        delta = (datetime.now(timezone.utc) - t).total_seconds()
        if delta < 0:
            return ""
        if delta < 60:
            return " · 刚刚"
        if delta < 3600:
            return f" · {int(delta // 60)} 分钟前"
        if delta < 86400:
            return f" · {int(delta // 3600)} 小时前"
        return f" · {int(delta // 86400)} 天前"
    except Exception:  # noqa: BLE001
        return ""


def issue_with_hint(aid: str, issue: dict | None) -> dict | None:
    """给处方补上「上次这样修好了」的归因建议（样本不足则不加）。"""
    if not issue:
        return issue
    try:
        text = attribution.suggestion_text(aid, issue["code"])
        hist = attribution.action_history(aid, issue["code"])
        best = hist.get("best")
    except Exception:  # noqa: BLE001
        return issue
    if not text or not best:
        return issue
    return {**issue, "history_hint": {"text": text, **best}}


def health(aid: str, rt: dict, stats: dict | None = None) -> list[list[str]]:
    """概览页「健康」卡片，返回 [标签, 值, 状态]，状态 ∈ ok|warn|dim。

    **只返回真正算得出的指标**。UI-SPEC 原本列了四行，其中「游戏连接」
    「模拟器响应」最初因为误判「没有数据源」而缺行；后来在真实日志里
    找到了现成信号（前台包名 / 黑屏告警 / adb 超时），才补齐为五行。
    无数据时一律给 `—` + `dim`，绝不编一个数。
    """
    rows: list[list[str]] = []

    # 「今日」两行都来自同一次统计（调用方可以传入，避免一次快照查两遍库）。
    # 统计口径是「本地自然日 00:00 起」，不是最近 24 小时 —— 后者会把昨晚的运行
    # 算进今天，导致概览的成功率和历史页对不上（实测 67.9% vs 67.3%）。
    try:
        st = stats if stats is not None else daily_stats(aid, days=1)
        today = st.get("totals") or {}
    except Exception:  # noqa: BLE001
        today = None
        st = None

    if st is None:
        # 统计不可用（DB 坏了/还没建）时给占位，不拿进程内计数器冒充「今日」
        rows.append(["今日成功率", "—", "dim"])
        rows.append(["今日完成", "—", "dim"])
    else:
        ok = int(today.get("ok") or 0)
        fail = int(today.get("fail") or 0)
        denom = ok + fail  # 与 history.daily_stats 的成功率口径一致
        if denom:
            pct = round(ok / denom * 100, 1)
            rows.append(["今日成功率", f"{pct}%", "ok" if pct >= 80 else "warn"])
        else:
            rows.append(["今日成功率", "—", "dim"])
        done = int(today.get("total") or 0)
        rows.append(["今日完成", f"{done} 项", "ok" if done else "dim"])

    # ── 游戏连接 ──
    # 依据 tap 上报的 [Package_name]：前台是桌面 launcher 就说明游戏没在跑。
    dev = rt.get("device") or {}
    if "game_running" in dev:
        if dev.get("game_running"):
            rows.insert(0, ["游戏连接", "正常", "ok"])
        else:
            pkg = dev.get("package") or ""
            rows.insert(0, ["游戏连接", "未运行" + (f"（{pkg.split('.')[-1]}）" if pkg else ""), "warn"])
    else:
        rows.insert(0, ["游戏连接", "—", "dim"])

    # ── 模拟器响应 ──
    # 黑屏告警 = 截图全黑 = 模拟器息屏/无响应；adb 超时是更严重的同类问题。
    # 只看最近 10 分钟：历史异常不该一直挂着吓人。
    def _recent(key: str, minutes: int = 10) -> bool:
        ts = dev.get(key)
        if not ts:
            return False
        try:
            t = datetime.fromisoformat(str(ts).replace("Z", "+00:00"))
            if t.tzinfo is None:
                t = t.replace(tzinfo=timezone.utc)
            return (datetime.now(timezone.utc) - t) < timedelta(minutes=minutes)
        except Exception:  # noqa: BLE001
            return False

    if _recent("last_adb_at"):
        rows.insert(1, ["模拟器响应", "adb 超时", "warn"])
    elif _recent("last_black_at"):
        rows.insert(1, ["模拟器响应", "出图异常" + rel_time(dev.get("last_black_at")), "warn"])
    elif dev:
        rows.insert(1, ["模拟器响应", "正常", "ok"])
    else:
        rows.insert(1, ["模拟器响应", "—", "dim"])

    le = rt.get("last_error")
    if le and le.get("code"):
        rows.append(["上次失败", f"{issue_text.title(le['code'])}{rel_time(le.get('at'))}", "warn"])
    else:
        rows.append(["上次失败", "—", "dim"])

    return rows


def snapshot_account(aid: str, a: dict, rt: dict, seq: int) -> dict:
    """账号的完整投影，**WS snapshot 与 REST 共用**，防止两处字段漂移。

    `rt` = `_project(aid)` 的结果，`seq` = `SEQ.get(aid, 0)`。
    账号可能是自动发现的、还没有任何事件，所以 seq 用 `.get` 而不是 `[]`。
    """
    # 今日统计只查一次库：快照里的 stats 和健康卡片共用，避免同一账号查两遍。
    today = None
    try:
        today = daily_stats(aid, days=1)
    except Exception:  # noqa: BLE001 - 统计失败不能拖垮整个账号投影
        today = None
    totals = (today or {}).get("totals") or {}
    done = int(totals.get("total") or 0)
    avg = totals.get("avg_duration_s")

    le = rt.get("last_error")
    issue = None
    if le:
        code = le.get("code") or "UNKNOWN"
        issue = {
            "code": code,
            "title": issue_text.title(code),
            "desc": issue_text.describe(code, le),
            "actions": le.get("actions") or [],
            "has_screenshot": bool(le.get("screen_dir")),
            "at": le.get("at"),
            "repair": le.get("repair") or None,
            "domain": le.get("domain") or "",
            "fingerprint": le.get("fingerprint") or "",
            "repeat": le.get("repeat") or 1,
            "handling": le.get("handling") or None,
        }
    sched = (project_schedule(rt["schedule_raw"])
             if rt.get("schedule_raw") else rt.get("schedule") or [])

    def _next_task() -> dict:
        """墙卡/头部显示的「下一步」：schedule 里第一个未来的非 running 项。"""
        now = datetime.now().astimezone()
        best, best_at = None, None
        for b in sched:
            if b.get("st") == "running":
                continue
            raw = b.get("next_run")
            if not raw:
                continue
            try:
                t = datetime.fromisoformat(str(raw))
            except (TypeError, ValueError):
                continue
            if t.tzinfo is None:
                t = t.replace(tzinfo=now.tzinfo)
            if t <= now:
                continue
            if best_at is None or t < best_at:
                best, best_at = b, t
        if not best:
            return {"task": "—", "label": "—", "at": "—"}
        at = best.get("s") or best_at.strftime("%H:%M")
        if best_at.date() != now.date():
            at = f"{best_at.month:02d}-{best_at.day:02d} {best_at.strftime('%H:%M')}"
        return {"task": best.get("task"), "label": best.get("label"), "at": at}

    return {
        **a,
        "state": a["state"],
        "last_seq": seq,
        "current": {**rt["current"],
                    "task": rt["current"].get("task") or "—",
                    "task_label": _i18n.tr_text(rt["current"].get("task") or "—")},
        "stats": {
            "done": done,
            "total": int(totals.get("total") or done or 0),
            "ok": int(totals.get("ok") or 0),
            "fail": int(totals.get("fail") or 0),
            # 成功/失败任务的总耗时（不是平均值）；界面显示「总耗时」。
            "dur_s": int(totals.get("dur_sum") or 0),
            "avg": avg if avg else "—",
        },
        # 实时重算 day：rt 里缓存的那份是「事件到达时」的标签，可能已经过夜。
        # 有 schedule_raw 就用它重算；没有（纯合成数据/测试）则退回缓存值。
        "schedule": sched,
        "next": _next_task(),
        "queue": rt["queue"],
        "issue": issue_with_hint(aid, issue),
        "handling": le.get("handling") if le else None,
        "health": health(aid, rt, stats=today),
        # 状态迁移（最近 5 次，新的在前）
        "transitions": list(reversed((rt.get("transitions") or [])[-5:])),
    }
