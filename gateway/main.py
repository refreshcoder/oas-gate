import asyncio, json, time, uuid
from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse, JSONResponse
from pathlib import Path

from engine.store import init_db, append_event, DB, NDJSON_DIR
from engine.tap import tail_loop
from engine import retention
from engine.commands import IdempotencyStore, ActionDeduper, CommandError
from engine.proc import ProcManager
from engine.actions import plan as plan_action, PROCESS_ACTIONS, NON_EXECUTABLE
from engine.schema import build_form_schema, flatten as flatten_schema
from engine.hotload import push_to_oas, infer_types
from engine.history import list_runs, daily_stats
from engine import notifications as NOTIF
from engine import env_probe
from engine import issue_text
from engine import attribution
from engine.ai_orchestrator import AiOps, build_context
from engine.screens import collect_images, resolve_path, pick_images
from fastapi import Header, Body, HTTPException
from pathlib import Path as _Path
import os as _os
import sqlite3

app = FastAPI(title="OAS Cockpit Gateway", version="0.1.0")
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])

# in-memory seq counters
SEQ: dict[str, int] = {}
TICK = {"n":37}
# 账号只从 OAS 的 config/*.json 自动发现（见 discover_accounts）。
# 没有任何预置/演示账号：假账号会让人以为引擎真的在跑。
ACCOUNTS: dict[str, dict] = {}
CLIENTS: list[WebSocket] = []

# 事件留存天数。默认 30 而不是 TASKS.md 写的 14：
# attribution.LOOKBACK_DAYS=30，14 天会静默缩短「上次这样修好了」的样本窗口。
RETENTION_DAYS = int(_os.environ.get("OAS_RETENTION_DAYS", str(retention.DEFAULT_RETENTION_DAYS))
                     or retention.DEFAULT_RETENTION_DAYS)


def discover_accounts():
    """从 OAS 的 config/*.json 发现账号，补进 ACCOUNTS。

    OAS 用「配置文件名 = 账号名」。硬编码的 3 个演示账号保留，但真实账号
    也应该出现——否则向导创建的账号重启后就消失了。
    template 是模板，不算账号。
    """
    if not _OAS_ROOT:
        return
    cfg = _Path(_OAS_ROOT) / "config"
    if not cfg.is_dir():
        return
    for fp in cfg.glob("*.json"):
        name = fp.stem
        if name in ("template",) or name.startswith("deploy"):
            continue
        ACCOUNTS.setdefault(name, {
            "id": name, "name": name, "emu": getattr(ACCOUNTS.get(name, {}), "emu", "") or "—",
            "state": "IDLE",
        })

def next_seq(acc):
    SEQ[acc]+=1
    return SEQ[acc]

def now_iso():
    return time.strftime("%Y-%m-%dT%H:%M:%S+08:00", time.localtime())

async def broadcast(msg):
    dead=[]
    for ws in CLIENTS:
        try: await ws.send_json(msg)
        except Exception: dead.append(ws)
    for d in dead:
        if d in CLIENTS: CLIENTS.remove(d)

def restore_seq():
    con = sqlite3.connect(DB); cur = con.cursor()
    for aid in SEQ:
        cur.execute("SELECT COALESCE(MAX(seq),0) FROM events WHERE acc=?", (aid,))
        SEQ[aid] = cur.fetchone()[0]
    con.close()

EVENT_ROOT = _Path(_os.environ.get("OAS_EVENT_ROOT", "")) if _os.environ.get("OAS_EVENT_ROOT") else None
# 执行面：仅当显式指定 OAS_ROOT 且存在 script.py 时才接管进程
_OAS_ROOT = _os.environ.get("OAS_ROOT")
# OAS_PYTHON：用哪个解释器起 OAS。宿主有 conda/pyenv 环境时必设，
# 否则 python3 可能不是 3.10，OAS 依赖装不上。
PROC = ProcManager(
    oas_root=_Path(_OAS_ROOT),
    python=_os.environ.get("OAS_PYTHON") or "python3",
) if _OAS_ROOT else None

# 配置 schema 来源：OAS 的构建产物 args.json
ARGS_JSON = (_Path(_OAS_ROOT) / "module/config/argument/args.json") if _OAS_ROOT else None
OPTIONS_JSON = (_Path(_OAS_ROOT) / "module/config/argument/options.json") if _OAS_ROOT else None
# x-ui 覆盖表（方案 B）：随 gateway 走，不放 OAS 仓库
UI_OVERRIDES = _Path(__file__).resolve().parents[0] / "ui-overrides.json"
# OAS 自己的 FastAPI（热加载走它）。未配置则降级为直接写文件。
OAS_SERVER = _os.environ.get("OAS_SERVER_URL", "")

# AI 托管：默认 report（只给建议不执行）。需 AI_API_KEY + AI_MODE=auto 才自动执行。
AI = AiOps(
    api_key=_os.environ.get("AI_API_KEY", ""),
    model=_os.environ.get("AI_MODEL", "deepseek-chat"),
    mode=_os.environ.get("AI_MODE", "report"),
    daily_limit=int(_os.environ.get("AI_DAILY_LIMIT", "20") or 20),
    base_url=_os.environ.get("AI_BASE_URL", "https://api.deepseek.com"),
)
_SCHEMA_CACHE: dict = {"rev": None, "data": None}


def load_schema() -> dict | None:
    """带 mtime 缓存的 schema 读取；OAS 重新生成 args.json 后自动失效。"""
    if not ARGS_JSON or not ARGS_JSON.exists():
        return None
    st = ARGS_JSON.stat()
    sig = f"{int(st.st_mtime)}-{st.st_size}"
    if _SCHEMA_CACHE["rev"] != sig:
        _SCHEMA_CACHE["data"] = build_form_schema(ARGS_JSON, OPTIONS_JSON, UI_OVERRIDES)
        sig += f"/ui{int(UI_OVERRIDES.stat().st_mtime)}" if UI_OVERRIDES.exists() else ""
        _SCHEMA_CACHE["rev"] = sig
    return _SCHEMA_CACHE["data"]



@app.on_event("shutdown")
async def shutdown():
    if PROC is not None:
        PROC.shutdown()


@app.on_event("startup")
async def startup():
    global ENV
    init_db()
    discover_accounts()
    # 探测本机能力：界面据此隐藏不可用按钮
    ENV = env_probe.probe(_OAS_ROOT, _os.environ.get("OAS_PYTHON") or "python3",
                          OAS_SERVER, _os.environ.get("OAS_EVENT_ROOT"))
    print(f"[env] capabilities = {ENV.get('capabilities')}", flush=True)
    restore_seq()
    if EVENT_ROOT is not None:
        print(f"[tap] tailing {EVENT_ROOT}", flush=True)
        asyncio.create_task(tail_loop(EVENT_ROOT, on_tap_event))
    else:
        print("[tap] 未设置 OAS_EVENT_ROOT -> 不读事件（界面保持空）", flush=True)

    # 事件留存：定期清理过期 NDJSON + DB 行（TASKS.md 承诺但一直没实现）。
    # 两个根都清：tap 的权威事件目录 + gateway 自己的镜像目录。
    print(f"[retention] 保留 {RETENTION_DAYS} 天（OAS_RETENTION_DAYS 可调）", flush=True)
    asyncio.create_task(retention.retention_loop(
        roots=[p for p in (EVENT_ROOT, NDJSON_DIR) if p is not None],
        db_path=DB,
        days=RETENTION_DAYS,
    ))


async def on_tap_event(acc: str, evt: dict):
    """tap 产出的事件：入 DB + 广播。"""
    seq = evt.get("seq")
    if isinstance(seq, int):
        SEQ[acc] = max(SEQ.get(acc, 0), seq)
    append_event(acc, evt)
    rt = _project(acc)
    t = evt.get("type"); d = evt.get("data") or {}
    # 就绪信号：引擎真的开始干活了（不是「进程起来了」）
    if PROC is not None and t in ("state.changed", "task.started", "task.step", "schedule.changed"):
        PROC.mark_ready(acc)
    if t == "state.changed":
        ACCOUNTS.setdefault(acc, {"id": acc, "name": acc, "emu": "", "state": "IDLE"})
        ACCOUNTS[acc]["state"] = d.get("to", ACCOUNTS[acc]["state"])
        # 状态迁移历史（UI-SPEC §4.2 的「状态迁移（最近 5 次）」卡片）。
        # 之前前端有渲染循环但服务端从不提供数据，卡片永远空白。
        rt_tr = _project(acc)
        trs = rt_tr.setdefault("transitions", [])
        trs.append({
            "t": (evt.get("ts") or "")[11:19] or "—",
            "from": d.get("from") or "—",
            "to": d.get("to") or "—",
            "by": d.get("by") or "—",
            "why": d.get("reason") or "",
        })
        del trs[:-5]
    elif t == "error":
        # 引擎报错：契约里 NEEDS_HUMAN 类错误必须让账号进入需处理态，
        # 否则前端看不到处方卡片（错误就白报了）
        code = d.get("code")
        ACCOUNTS.setdefault(acc, {"id": acc, "name": acc, "emu": "", "state": "IDLE"})
        cur = ACCOUNTS[acc]["state"]
        # HUMAN_TAKEOVER 是错误码；NEEDS_HUMAN 是状态。两者解耦，
        # 避免"状态机"和"错误码"互相牵连。
        if code == "HUMAN_TAKEOVER" and cur != "NEEDS_HUMAN":
            # 补一条 state.changed，保证前端只依赖 state.changed 更新状态
            ev2 = _emit_synthetic(acc, "state.changed",
                                  {"from": cur, "to": "NEEDS_HUMAN", "by": "engine",
                                   "reason": d.get("hint") or "引擎请求人工处理"})
            ACCOUNTS[acc]["state"] = "NEEDS_HUMAN"
            await _publish(acc, ev2)
        # screen_dir 必须留下：前端要靠它渲染「看截图」，用户也可能事后回看
        # 同一次故障常连发多条 error（"Task X failed 3 times" + "Request human takeover"）。
        # 后者往往不带 task/times，直接覆盖会把前面的有用信息冲掉，
        # 处方卡片就退化成最简版本。所以**只补齐、不抹掉**已有字段。
        prev = rt.get("last_error") or {}
        merged = dict(prev)
        merged.update({
            "code": code,
            "hint": d.get("hint") or prev.get("hint"),
            "actions": d.get("actions") or prev.get("actions") or [],
            "screen_dir": d.get("screen_dir") or prev.get("screen_dir"),
            "task": d.get("task") or prev.get("task"),
            "times": d.get("times") or prev.get("times"),
            "at": evt.get("ts"),
        })
        rt["last_error"] = merged
        # AI 托管：先记账，再判断是否值得惊动模型（自恢复失败才触发）
        repeat = AI.record_failure(acc, code)
        should, why = AI.should_trigger(acc, code)
        if should:
            AI.mark_triggered(acc, code)
            asyncio.create_task(_ai_takeover(acc, code, d, repeat))
    elif t == "log":
        logs = rt.setdefault("recent_logs", [])
        logs.append({"level": d.get("level"), "text": d.get("text", "")})
        del logs[:-40]
    elif t == "device.state":
        # 设备健康信号（tap 侧已节流）。只存"最后一次"和"最近发生时间"，
        # 不做窗口统计 —— 窗口在 _health() 里按需算，避免这里堆积状态。
        dev = rt.setdefault("device", {})
        kind = d.get("kind")
        if kind == "package":
            dev["package"] = d.get("package")
            dev["game_running"] = bool(d.get("game_running"))
            dev["package_at"] = evt.get("ts")
        elif kind == "game_stopped":
            dev["game_running"] = False
            dev["game_stopped_at"] = evt.get("ts")
        elif kind == "black_screen":
            dev["last_black_at"] = evt.get("ts")
            dev["black_count"] = int(dev.get("black_count") or 0) + 1
        elif kind == "adb_timeout":
            dev["last_adb_at"] = evt.get("ts")
            dev["adb_count"] = int(dev.get("adb_count") or 0) + 1
    elif t == "task.started":
        rt["current"] = {"task": d.get("task", "—"), "step": "开始", "progress": 0.0}
    elif t == "task.step":
        # tap 的 step 可能不带 progress，保留上一次的进度
        rt["current"] = {"task": rt["current"].get("task"), "step": d.get("step", ""),
                         "progress": d.get("progress", rt["current"].get("progress", 0.0))}
    elif t == "task.finished":
        rt["stats"]["done"] = rt["stats"].get("done", 0) + 1
        if d.get("result") == "ok": rt["stats"]["ok"] = rt["stats"].get("ok", 0) + 1
        elif d.get("result") == "fail": rt["stats"]["fail"] = rt["stats"].get("fail", 0) + 1
    elif t == "schedule.changed":
        rt["schedule_raw"] = d
        rt["schedule"] = project_schedule(d)
    await broadcast({"type": "event", "event": evt})


# tap 上报的运行时投影（无 tap 数据时为空）
RUNTIME: dict[str, dict] = {}


def project_schedule(d: dict, now=None) -> list[dict]:
    """OAS 的 get_schedule_data() -> 前端时间轴需要的 [{task,s,e,st,day}]。

    OAS 原结构（module/config/config.py:244）：
        {running: {name,next_run}|{}, pending: [{name,next_run}], waiting: [...]}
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
        # OAS 只给起始时刻（next_run），**不提供时长**。
        # 不要伪造结束时间：曾经的 e=s+30min 是估算值，会把宽度色块和
        # 明细里的「09:00–09:30」误导成精确区间。宁可只给 s。
        day = "今天" if t.date() == now.date() else ("明日" if (t.date() - now.date()).days == 1 else t.strftime("%m-%d"))
        out.append({"task": name, "s": f"{t.hour:02d}:{t.minute:02d}",
                    "st": status, "day": day, "next_run": str(nr)})

    add(d.get("running"), "running")
    for p in d.get("pending") or []:
        add(p, "planned")
    for w in d.get("waiting") or []:
        add(w, "waiting")
    out.sort(key=lambda b: b["s"])
    return out


def _project(acc: str) -> dict:
    return RUNTIME.setdefault(acc, {"current": {"task": "—", "step": "等待事件", "progress": 0.0},
                                    "stats": {"done": 0, "ok": 0, "fail": 0, "avg": "—"},
                                    "schedule": [], "queue": []})


async def _ai_takeover(acc: str, code: str, evt_data: dict, repeat: int):
    """AI 托管：判定 -> 报告或执行 -> 失败退回人工。

    额度在这里扣（不是在 should_trigger 里），保证"判定了才算用掉"。
    """
    if not AI.consume_quota(acc):
        return
    a = ACCOUNTS.get(acc) or {"name": acc, "state": "IDLE"}
    rt = _project(acc)
    recent = [l.get("text", "") for l in (rt.get("recent_logs") or [])][-12:]
    ctx = build_context(acc, a.get("name", acc), evt_data, repeat,
                        a.get("state", "IDLE"), rt["current"].get("task"), recent)
    # 截图惰性加载：默认**不读盘**，只有 AI 两轮判定认为"文本不够"时才拉图。
    # 这样纯文本能解决的情况完全不产生图片成本。
    oas_root = _Path(_OAS_ROOT) if _OAS_ROOT else None
    screen_dir = evt_data.get("screen_dir")

    def _images_provider():
        return collect_images(screen_dir, oas_root)

    decision = await asyncio.to_thread(AI.decide, ctx, None, _images_provider)
    ctx["image_count"] = decision.meta.get("images", 0)

    # 无论成败都发一条 ai.decision 事件，让界面能看到"AI 想了什么"
    evt = _emit_synthetic(acc, "ai.decision", {
        **decision.to_event_data(),
        "mode": AI.mode,
        "code": code,
        "repeat": repeat,
        "images": decision.meta.get("images", 0),
        "stage": decision.meta.get("stage", "text"),
        "vision_reason": decision.meta.get("vision_reason", ""),
        "screen_dir": screen_dir,
    })
    await _publish(acc, evt)

    if not decision.ok:
        # 三条失败路径（超时/超额度/给不出合法动作）统一退回人工
        await _ensure_needs_human(acc, f"AI 无法处理：{decision.error or decision.reason}")
        return

    if AI.mode == "auto" and decision.action:
        # 复用人工点击的同一条执行路径，行为完全一致
        try:
            # span 必须唯一：用固定 "ai" 会被 ACTIONS_DEDUP 当成 10 秒内重复
            # 而拒掉——AI 的每次决策都是一次独立尝试。
            res = await run_action(acc, decision.action,
                                   {"span": f"ai:{acc}:{code}:{int(time.time())}"})
            ev = _emit_synthetic(acc, "ai.executed",
                                 {"action": decision.action,
                                  "result": res if isinstance(res, dict) else None})
            await _publish(acc, ev)
        except Exception as e:  # noqa: BLE001
            await _ensure_needs_human(acc, f"AI 动作执行失败：{e}")


async def _ensure_needs_human(acc: str, reason: str):
    ACCOUNTS.setdefault(acc, {"id": acc, "name": acc, "emu": "", "state": "IDLE"})
    cur = ACCOUNTS[acc]["state"]
    if cur == "NEEDS_HUMAN":
        return
    ev = _emit_synthetic(acc, "state.changed",
                         {"from": cur, "to": "NEEDS_HUMAN", "by": "ai", "reason": reason})
    ACCOUNTS[acc]["state"] = "NEEDS_HUMAN"
    await _publish(acc, ev)


@app.get("/api/env")
async def get_env(refresh: bool = False):
    """本机能力探测：前端据此**隐藏**不可用的按钮，而不是让人点了才失败。"""
    return env_probe.probe(_OAS_ROOT, _os.environ.get("OAS_PYTHON") or "python3",
                           OAS_SERVER, _os.environ.get("OAS_EVENT_ROOT"),
                           refresh=refresh)


@app.get("/api/accounts/{aid}/attribution")
async def get_attribution(aid: str, code: str | None = None):
    """动作归因：该账号在该错误码下，哪个动作历史上最有效。

    判定标准见 engine/attribution.py —— `action.result.ok` 不算修好，
    还要求之后 30 分钟内同一错误码不再出现。
    """
    _acc_or_404(aid)
    rt = _project(aid)
    target = code or (rt.get("last_error") or {}).get("code")
    if not target:
        return {"code": None, "best": None, "stats": {}}
    hist = attribution.action_history(aid, target)
    hist["code"] = target
    hist["min_samples"] = attribution.MIN_SAMPLES
    return hist


@app.get("/api/notifications")
async def get_notifications(include_dismissed: bool = False):
    """需决策项（契约 §5）。从 error 事件聚合，已读/忽略状态持久化在 SQLite。"""
    items = NOTIF.list_notifications(include_dismissed=include_dismissed)
    return {"items": items, "unread": sum(1 for i in items if not i["read"])}


@app.post("/api/notifications/read")
async def post_notifications_read(payload: dict = Body(default={})):
    """标记已读。`{ids: ["acc:code", ...]}`，ids 省略表示全部已读。"""
    ids = payload.get("ids")
    n = NOTIF.mark_read(ids if isinstance(ids, list) else None)
    return {"marked": n}


@app.post("/api/notifications/dismiss")
async def post_notifications_dismiss(payload: dict = Body(default={})):
    ids = payload.get("ids") or []
    n = NOTIF.dismiss(ids if isinstance(ids, list) else [])
    return {"dismissed": n}


def _snapshot_account(aid: str, a: dict) -> dict:
    """账号的完整投影，**WS snapshot 与 REST 共用**，防止两处字段漂移。"""
    rt = _project(aid)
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
        }
    return {
        **a,
        "state": a["state"],
        # SEQ.get：账号可能是自动发现的、还没有任何事件，用 [] 会 KeyError
        "last_seq": SEQ.get(aid, 0),
        "current": rt["current"],
        "stats": rt["stats"],
        "schedule": rt["schedule"],
        "queue": rt["queue"],
        "issue": _issue_with_hint(aid, issue),
        "health": _health(aid, rt),
        # 状态迁移（最近 5 次，新的在前）
        "transitions": list(reversed((rt.get("transitions") or [])[-5:])),
    }


def _issue_with_hint(aid: str, issue: dict | None) -> dict | None:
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


def _rel_time(iso: str | None) -> str:
    """把 ISO 时间转成「· 3 分钟前」。解析失败返回空串。"""
    if not iso:
        return ""
    try:
        from datetime import datetime as _dt, timezone as _tz
        t = _dt.fromisoformat(str(iso).replace("Z", "+00:00"))
        if t.tzinfo is None:
            t = t.replace(tzinfo=_tz.utc)
        delta = (_dt.now(_tz.utc) - t).total_seconds()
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


def _health(aid: str, rt: dict) -> list[list[str]]:
    """概览页「健康」卡片。

    **只返回真正算得出的指标**。UI-SPEC 原本还有「游戏连接」「模拟器响应」，
    那需要设备层耗时数据，tap 目前不采集 —— 与其编一个数，不如不显示。
    返回 [标签, 值, 状态]，状态 ∈ ok|warn|dim。
    """
    rows: list[list[str]] = []

    # 今日成功率（来自已落库的 task.finished）
    try:
        st = daily_stats(aid, days=1)
        total = sum(t["ok"] + t["fail"] for t in st["tasks"])
        ok = sum(t["ok"] for t in st["tasks"])
        if total:
            pct = round(ok / total * 100, 1)
            rows.append(["今日成功率", f"{pct}%", "ok" if pct >= 80 else "warn"])
        else:
            rows.append(["今日成功率", "—", "dim"])
    except Exception:  # noqa: BLE001
        rows.append(["今日成功率", "—", "dim"])

    done = int((rt.get("stats") or {}).get("done") or 0)
    rows.append(["今日完成", f"{done} 项", "ok" if done else "dim"])

    # ── 游戏连接 ──
    # 依据 tap 上报的 [Package_name]：前台是桌面 launcher 就说明游戏没在跑。
    dev = rt.get("device") or {}
    if "game_running" in dev:
        if dev.get("game_running"):
            rows.insert(0, ["游戏连接", "正常", "ok"])
        else:
            pkg = dev.get("package") or ""
            # 包名能给就给（排查时有用），但不喧宾夺主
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
            from datetime import datetime as _dt, timezone as _tz, timedelta as _td
            t = _dt.fromisoformat(str(ts).replace("Z", "+00:00"))
            if t.tzinfo is None:
                t = t.replace(tzinfo=_tz.utc)
            return (_dt.now(_tz.utc) - t) < _td(minutes=minutes)
        except Exception:  # noqa: BLE001
            return False

    recent_black = _recent("last_black_at")
    recent_adb = _recent("last_adb_at")
    if recent_adb:
        rows.insert(1, ["模拟器响应", "adb 超时", "warn"])
    elif recent_black:
        rows.insert(1, ["模拟器响应", "出图异常" + _rel_time(dev.get("last_black_at")), "warn"])
    elif dev:
        rows.insert(1, ["模拟器响应", "正常", "ok"])
    else:
        rows.insert(1, ["模拟器响应", "—", "dim"])

    le = rt.get("last_error")
    if le and le.get("code"):
        rows.append(["上次失败", f"{issue_text.title(le['code'])}{_rel_time(le.get('at'))}", "warn"])
    else:
        rows.append(["上次失败", "—", "dim"])

    return rows


@app.get("/api/accounts")
async def list_accounts():
    return [_snapshot_account(aid, a) for aid, a in ACCOUNTS.items()]


START_READY_TIMEOUT = 30.0

# 环境能力探测结果（启动时填，/api/env?refresh=1 可重探）
ENV: dict = {"capabilities": [], "checks": {}}


IDEMPOTENCY = IdempotencyStore()
ACTIONS_DEDUP = ActionDeduper()
VALID_ACTIONS = set(PROCESS_ACTIONS) | set(NON_EXECUTABLE)


def _acc_or_404(aid: str) -> dict:
    a = ACCOUNTS.get(aid)
    if not a:
        raise HTTPException(status_code=404, detail={"code": "NOT_FOUND", "message": f"账号 {aid} 不存在", "hint": ""})
    return a


def _emit_synthetic(acc: str, type_: str, data: dict) -> dict:
    """gateway 自己产生的事件（用户发起的启停等），并入同一 seq 空间。"""
    SEQ[acc] = SEQ.get(acc, 0) + 1
    evt = {"v": 1, "seq": SEQ[acc], "ts": now_iso(), "acc": acc,
           "run": data.pop("_run", None), "type": type_, "span": None, "parent": None, "data": data}
    append_event(acc, evt)
    return evt


async def _publish(acc: str, evt: dict):
    await broadcast({"type": "event", "event": evt})


@app.post("/api/accounts")
async def create_account(payload: dict = Body(default={})):
    """新建账号（向导用）。写一份 OAS 配置，并向 ACCOUNTS 登记。"""
    name = (payload.get("name") or "").strip()
    if not name:
        raise HTTPException(status_code=400, detail={
            "code": "BAD_NAME", "message": "账号名不能为空", "hint": ""})
    aid = "".join(c for c in name if c.isalnum() or c in "_-")
    if not aid:
        raise HTTPException(status_code=400, detail={
            "code": "BAD_NAME", "message": "账号名至少要含一个字母或数字", "hint": ""})
    if aid in ACCOUNTS or aid == "template":
        raise HTTPException(status_code=409, detail={
            "code": "EXISTS", "message": f"账号 {aid} 已存在", "hint": "换个名字"})

    emu = payload.get("emulator") or {}
    serial = emu.get("serial") or "127.0.0.1:16384"

    created_file = None
    if _OAS_ROOT:
        tpl = _Path(_OAS_ROOT) / "config" / "template.json"
        dst = _Path(_OAS_ROOT) / "config" / f"{aid}.json"
        try:
            if tpl.exists() and not dst.exists():
                data = json.loads(tpl.read_text(encoding="utf-8"))
                data["config_name"] = aid
                data.setdefault("script", {}).setdefault("emulator", {})["serial"] = serial
                dst.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
                created_file = str(dst)
        except Exception as e:  # noqa: BLE001
            raise HTTPException(status_code=500, detail={
                "code": "WRITE_FAILED", "message": f"写配置文件失败：{e}", "hint": ""})

    ACCOUNTS[aid] = {"id": aid, "name": name, "emu": emu.get("kind") or "—", "state": "IDLE"}
    evt = _emit_synthetic(aid, "state.changed",
                          {"from": None, "to": "IDLE", "by": "user", "reason": "通过向导创建"})
    await _publish(aid, evt)
    return {"id": aid, "name": name, "config_file": created_file}


@app.post("/api/accounts/{aid}/runs", status_code=202)
async def start_run(aid: str, payload: dict = Body(default={}),
                    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key")):
    a = _acc_or_404(aid)
    # 幂等优先：同一 key 的重复请求必须返回同一回执，哪怕状态已变
    run_id, created = IDEMPOTENCY.get_or_create(idempotency_key)
    if not created:
        return {"accepted": True, "run_id": run_id, "replayed": True}
    if a["state"] in ("RUNNING", "PREPARING"):
        raise HTTPException(status_code=409, detail={"code": "ALREADY_RUNNING",
                                                     "message": "该账号已在运行", "hint": ""})
    if created:
        if PROC is not None:
            ok, msg = PROC.start(aid)
            if not ok:
                raise HTTPException(status_code=409, detail={"code": "START_FAILED",
                                                             "message": msg, "hint": ""})
        evt = _emit_synthetic(aid, "state.changed",
                              {"from": a["state"], "to": "PREPARING", "by": "user",
                               "reason": "用户点击开始", "_run": run_id})
        a["state"] = "PREPARING"
        await _publish(aid, evt)
        # 必须有下文：否则界面永远停在「PREPARING」，
        # 正是 UI-SPEC §6.1 禁止的"点了没反应"。
        if PROC is not None:
            asyncio.create_task(_watch_action_result(aid, "start", "start",
                                                     timeout=START_READY_TIMEOUT))
        else:
            # 没有进程管理能力时如实告知，而不是假装在启动
            asyncio.create_task(_fail_run(aid, "未启用进程管理（OAS_ROOT/OAS_PYTHON 未配好）"))
    return {"accepted": True, "run_id": run_id, "managed": PROC is not None}


@app.delete("/api/accounts/{aid}/runs/current", status_code=202)
async def stop_run(aid: str, idempotency_key: str | None = Header(default=None, alias="Idempotency-Key")):
    a = _acc_or_404(aid)
    if a["state"] in ("IDLE", "NEEDS_HUMAN"):
        raise HTTPException(status_code=409, detail={"code": "NOT_RUNNING",
                                                     "message": "该账号当前没有在运行", "hint": ""})
    _, created = IDEMPOTENCY.get_or_create(idempotency_key)
    if created:
        if PROC is not None:
            PROC.stop(aid)
        evt = _emit_synthetic(aid, "state.changed",
                              {"from": a["state"], "to": "IDLE", "by": "user", "reason": "用户停止"})
        a["state"] = "IDLE"
        await _publish(aid, evt)
    return {"accepted": True, "managed": PROC is not None}


@app.post("/api/accounts/{aid}/actions/{act}", status_code=202)
async def run_action(aid: str, act: str, payload: dict = Body(default={})):
    a = _acc_or_404(aid)
    if act not in VALID_ACTIONS:
        raise HTTPException(status_code=400, detail={"code": "INVALID_ACTION",
                                                     "message": f"未知动作 {act}", "hint": ""})
    span = payload.get("span") or f"acc:{aid}"
    dup = ACTIONS_DEDUP.seen(str(span), act)
    if dup:
        return {"accepted": True, "deduped": True, "executed": False,
                "message": "10 秒内已提交过相同动作，已忽略"}

    how, why_not = plan_action(act)
    if how is None:
        # 不能执行的动作：如实告知，不假装成功，也不改状态
        return {"accepted": True, "deduped": False, "executed": False,
                "message": why_not}

    executed = False
    message = ""

    if PROC is not None:
        if how == "restart":
            # 先停（若有），再起；停止失败不阻断启动尝试
            if PROC.is_running(aid):
                PROC.stop(aid)
            ok, msg = PROC.start(aid)
            executed = ok
            message = msg
            if not ok:
                raise HTTPException(status_code=409, detail={"code": "ACTION_FAILED",
                                                             "message": msg, "hint": ""})
        elif how == "stop":
            if PROC.is_running(aid):
                ok, msg = PROC.stop(aid)
                executed = ok
                message = msg
            else:
                message = "进程本就没有在运行"
                executed = True
    else:
        message = "未启用进程管理（OAS_ROOT 未设置），仅更新状态"

    # 状态流转仍以事件驱动，且只在动作真正生效时改
    if how == "restart":
        target = "RUNNING"
    elif how == "stop":
        target = "IDLE"
    else:
        target = a["state"]

    if target != a["state"]:
        evt = _emit_synthetic(aid, "state.changed",
                              {"from": a["state"], "to": target, "by": "user",
                               "reason": f"处方动作：{act}"})
        a["state"] = target
        await _publish(aid, evt)

    # 异步补发结果事件：202 只是"受理"，真正的成败要等引擎给证据
    if PROC is not None and executed:
        asyncio.create_task(_watch_action_result(aid, act, how))

    return {"accepted": True, "deduped": False, "executed": executed,
            "managed": PROC is not None, "message": message, "pending_result": executed}


async def _fail_run(aid: str, reason: str):
    """启动失败：发 action.result + 回到需处理，避免卡在 PREPARING。"""
    ev = _emit_synthetic(aid, "action.result",
                         {"action": "start", "ok": False, "reason": reason, "duration_ms": 0})
    await _publish(aid, ev)
    await _ensure_needs_human(aid, reason)


async def _watch_action_result(aid: str, act: str, how: str, timeout: float = 20.0):
    """等待动作**真正生效**，然后发 action.result 事件。

    这是对「202 之后没有下文」的补足：用户点完重连，界面应该从
    「重连中…」变成「重连成功，已从中断点继续」或「重连失败：原因」，
    而不是一直悬着。
    """
    started = time.monotonic()
    # 给 mark_ready 一个基准：只认这次动作之后的事件
    base = PROC._ready.get(aid, 0.0) if PROC else 0.0
    ok = False
    reason = ""
    try:
        if how == "start":
            # 等「引擎真的吐出第一条事件」或「进程挂了」，谁先来算谁
            deadline = started + timeout
            while time.monotonic() < deadline:
                code = PROC.exit_code(aid)
                if code is not None:
                    ok = False
                    reason = f"进程启动后退出（code {code}）"
                    break
                if PROC.marked_ready(aid, base):
                    ok = True
                    reason = "引擎已就绪"
                    break
                await asyncio.sleep(0.4)
            else:
                # 超时：进程还活着就认为起来了（有些账号首次启动慢）
                if PROC.is_running(aid):
                    ok = True
                    reason = "已启动（尚未收到事件，可能正在初始化）"
                else:
                    reason = "启动超时且进程已不在"
        elif how == "restart":
            deadline = started + timeout
            while time.monotonic() < deadline:
                code = PROC.exit_code(aid)
                if code is not None:
                    reason = f"进程启动后退出（code {code}）"
                    ok = False
                    break
                if PROC._ready.get(aid, 0.0) > base:
                    ok = True
                    reason = "引擎已就绪"
                    break
                await asyncio.sleep(0.2)
            else:
                reason = f"{int(timeout)} 秒内未见引擎事件"
        elif how == "stop":
            ok = not PROC.is_running(aid)
            reason = "进程已退出" if ok else "进程仍在运行"
    except Exception as e:  # noqa: BLE001
        reason = f"观察失败：{e}"

    evt = _emit_synthetic(aid, "action.result",
                          {"action": act, "ok": ok, "reason": reason,
                           "duration_ms": int((time.monotonic() - started) * 1000)})
    await _publish(aid, evt)
    # 状态必须跟着走：成功 -> RUNNING，失败 -> NEEDS_HUMAN。
    # 少了这一步，界面会永远停在「准备中」。
    if act == "start":
        if ok:
            cur = (ACCOUNTS.get(aid) or {}).get("state")
            if cur != "RUNNING":
                ACCOUNTS.setdefault(aid, {"id": aid, "name": aid, "emu": "", "state": "IDLE"})
                ev2 = _emit_synthetic(aid, "state.changed",
                                      {"from": cur, "to": "RUNNING", "by": "engine",
                                       "reason": reason})
                ACCOUNTS[aid]["state"] = "RUNNING"
                await _publish(aid, ev2)
        else:
            await _ensure_needs_human(aid, reason)


@app.get("/api/schema/tasks")
async def schema_tasks():
    """FormSchema 投影（契约 §7）。"""
    sc = load_schema()
    if sc is None:
        raise HTTPException(status_code=503, detail={
            "code": "SCHEMA_UNAVAILABLE",
            "message": "读不到 OAS 的 args.json（需要设置 OAS_ROOT）",
            "hint": "OAS_ROOT=<OAS 仓库> 启动 gateway",
        })
    return sc


# OAS 的用户配置目录（每个账号一个 json）
def _config_dir() -> _Path | None:
    if not _OAS_ROOT:
        return None
    d = _Path(_OAS_ROOT) / "config"
    return d if d.exists() else None


def _account_config_path(aid: str) -> _Path:
    d = _config_dir()
    if d is None:
        raise HTTPException(status_code=503, detail={"code": "NO_OAS_ROOT",
                                                     "message": "未设置 OAS_ROOT", "hint": ""})
    return d / f"{aid}.json"


@app.get("/api/accounts/{aid}/config")
async def get_account_config(aid: str):
    _acc_or_404(aid)
    path = _account_config_path(aid)
    if not path.exists():
        return {"values": {}, "rev": "", "exists": False}
    data = json.loads(path.read_text(encoding="utf-8"))
    st = path.stat()
    return {"values": data, "rev": f"{int(st.st_mtime)}-{st.st_size}", "exists": True}


@app.put("/api/accounts/{aid}/config")
async def put_account_config(aid: str, payload: dict = Body(...)):
    """写配置。乐观锁：payload.base_rev 必须与当前 rev 一致，否则 409。

    契约 §6：冲突时返回 409 + server_values，前端逐项对比，不做静默覆盖。
    """
    _acc_or_404(aid)
    path = _account_config_path(aid)
    values = payload.get("values") or {}
    base_rev = payload.get("base_rev")
    if not isinstance(values, dict) or not values:
        raise HTTPException(status_code=400, detail={"code": "EMPTY_PAYLOAD",
                                                     "message": "values 不能为空", "hint": ""})

    cur_rev = ""
    cur_values = {}
    if path.exists():
        cur_values = json.loads(path.read_text(encoding="utf-8"))
        st = path.stat()
        cur_rev = f"{int(st.st_mtime)}-{st.st_size}"

    if base_rev != cur_rev:
        raise HTTPException(status_code=409, detail={
            "code": "REV_CONFLICT",
            "message": "配置已被修改，请刷新后重试",
            "hint": "前端应逐项对比，不要静默覆盖",
            "server_values": cur_values,
            "server_rev": cur_rev,
        })

    # 校验：schema 里有的 key 才允许写，数值型要能转
    sc = load_schema() or {"groups": []}
    known = flatten_schema(sc)
    applied, rejected = [], {}
    def apply(node, keypath):
        k = keypath.split(".")
        # values 用扁平 key（组.字段）？OAS 配置是嵌套的，需要写回嵌套结构
        cur = node
        for part in k[:-1]:
            cur = cur.setdefault(part, {}) if isinstance(cur, dict) else {}
            if not isinstance(cur, dict):
                return
        cur[k[-1]] = values[keypath]

    merged = json.loads(json.dumps(cur_values)) if cur_values else {}
    hotload: dict[str, str] = {}
    for k, v in values.items():
        if known and k not in known:
            rejected[k] = "未知配置项"
            continue
        it = known.get(k) if known else None
        if it and it.get("type") == "number" and not isinstance(v, (int, float)):
            rejected[k] = "需要数字"
            continue
        try:
            apply(merged, k if len(k.split(".")) > 1 else k)
            applied.append(k)
        except Exception as e:  # noqa: BLE001
            rejected[k] = str(e)

    # 全部被拒绝时不落盘：否则会白白改 rev，让别的写入者误判冲突
    if not applied:
        return {"applied": [], "requires_restart": [], "rev": cur_rev,
                "rejected": rejected, "hotload": {}}

    # ① 先尝试让 OAS 自己改（它会 save() 并触发重载）——契约 §6 决策 3
    if OAS_SERVER:
        for k in list(applied):
            it = known.get(k) if known else None
            ok, msg = push_to_oas(OAS_SERVER, aid, k, values.get(k),
                                  types=infer_types(it.get("type") if it else None))
            hotload[k] = "oas" if ok else f"fallback: {msg}"
            if not ok:
                break            # OAS 不可用就不再逐条重试，整体降级

    got_oas = any(v == "oas" for v in hotload.values())
    if not got_oas:
        # ② 降级：直接写文件（离线可用，但引擎需重启才感知）
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(merged, ensure_ascii=False, indent=2), encoding="utf-8")
        st = path.stat()
        new_rev = f"{int(st.st_mtime)}-{st.st_size}"
    else:
        # OAS 已落盘，重新读一次拿到真实 rev
        if path.exists():
            st = path.stat()
            new_rev = f"{int(st.st_mtime)}-{st.st_size}"
        else:
            new_rev = cur_rev

    evt = _emit_synthetic(aid, "config.changed",
                          {"paths": applied, "by": "user", "requires_restart": [],
                           "values": {k: values[k] for k in applied if k in values}})
    await _publish(aid, evt)
    _SCHEMA_CACHE["rev"] = None

    return {"applied": applied, "requires_restart": [], "rev": new_rev,
            "rejected": rejected, "hotload": hotload,
            "hotloaded": got_oas}


@app.get("/api/accounts/{aid}/screenshot")
async def get_screenshot(aid: str, span: str | None = None, index: int = -1):
    """按需取一张错误截图（契约 §5）。**不缓存**，读完即走。

    - `span`：可选。不传则用该账号最近一次错误的截图目录
    - `index`：第几张，-1 表示最后一张（默认，即"出错那一刻"）
    """
    _acc_or_404(aid)
    rt = _project(aid)
    last = rt.get("last_error") or {}
    screen_dir = span or last.get("screen_dir")
    if not screen_dir:
        raise HTTPException(status_code=404, detail={
            "code": "NO_SCREENSHOT", "message": "没有可用的错误截图",
            "hint": "OAS 只在报错时保存截图（config/script/error/save_error）"})

    oas_root = _Path(_OAS_ROOT) if _OAS_ROOT else None
    d = resolve_path(screen_dir, oas_root)
    if d is None:
        raise HTTPException(status_code=404, detail={
            "code": "SCREENSHOT_NOT_FOUND", "message": f"截图目录不存在：{screen_dir}",
            "hint": "可能是容器路径未能映射；设置 OAS_CONTAINER_ROOT 或检查 OAS_ROOT"})

    files = pick_images(d, limit=999)     # 这里要全部，不是给 AI 的 3 张
    if not files:
        raise HTTPException(status_code=404, detail={
            "code": "SCREENSHOT_EMPTY", "message": f"目录里没有图片：{d}", "hint": ""})
    if index < 0:
        index = len(files) + index
    if index >= len(files) or index < 0:
        raise HTTPException(status_code=404, detail={
            "code": "INDEX_OUT_OF_RANGE", "message": f"索引越界，共 {len(files)} 张", "hint": ""})
    return FileResponse(str(files[index]), media_type="image/png",
                        headers={"Cache-Control": "no-store"})


@app.get("/api/accounts/{aid}/screenshots")
async def list_screenshots(aid: str, span: str | None = None):
    """列出该账号错误截图目录里的所有截图（供前端做翻页/缩略图）。"""
    _acc_or_404(aid)
    rt = _project(aid)
    last = rt.get("last_error") or {}
    screen_dir = span or last.get("screen_dir")
    if not screen_dir:
        return {"screen_dir": None, "count": 0, "items": []}
    oas_root = _Path(_OAS_ROOT) if _OAS_ROOT else None
    d = resolve_path(screen_dir, oas_root)
    if d is None:
        return {"screen_dir": screen_dir, "resolved": False, "count": 0, "items": []}
    files = pick_images(d, limit=999)
    return {
        "screen_dir": screen_dir,
        "resolved": True,
        "count": len(files),
        "items": [{"index": i, "name": f.name} for i, f in enumerate(files)],
    }


# 内置方案（契约 §5 `GET /schema/routines`）。
# 预计耗时来自历史 run 统计；没有历史时用下面的兜底值（标注为估算）。
ROUTINES = [
    {
        "id": "daily-basic",
        "name": "日常一键",
        "desc": "签到、寮务、委托、封印悬赏等日常，适合大多数情况",
        "tasks": ["DailyTrifles", "WantedQuests", "KekkaiUtilize", "Delegation",
                  "TalismanPass", "ExperienceYoukai"],
        "estimate_min": 35,
    },
    {
        "id": "signin-only",
        "name": "只签到",
        "desc": "最小执行集：只做签到类任务，几分钟结束",
        "tasks": ["DailyTrifles", "WantedQuests"],
        "estimate_min": 8,
    },
    {
        "id": "full",
        "name": "全部拉满",
        "desc": "含御魂、觉醒、探索等刷取任务，耗时最长",
        "tasks": ["DailyTrifles", "WantedQuests", "KekkaiUtilize", "Delegation",
                  "TalismanPass", "ExperienceYoukai", "GoldYoukai", "RealmRaid",
                  "Orochi", "AreaBoss", "AbyssShadows"],
        "estimate_min": 180,
    },
]


@app.get("/api/schema/routines")
async def get_routines(aid: str | None = None):
    """内置方案。若给 aid，用该账号历史统计校正预计耗时。"""
    hist = {}
    if aid and aid in ACCOUNTS:
        try:
            st = daily_stats(aid, days=7)
            hist = {t["task"]: t.get("avg_duration_s") for t in st["tasks"] if t.get("avg_duration_s")}
        except Exception:
            hist = {}

    out = []
    for r in ROUTINES:
        known = [hist[t] for t in r["tasks"] if t in hist]
        if known:
            est = int(sum(known) / len(known) * len(r["tasks"]) / 60)
            source = "history"
        else:
            est = r["estimate_min"]
            source = "estimate"
        out.append({**r, "estimate_min": max(1, est), "estimate_source": source})
    return out


@app.get("/api/accounts/{aid}/runs")
async def get_runs(aid: str, result: str | None = None, days: int = 30, limit: int = 200):
    """历史运行记录（契约 §5）。数据来自真实 task.started/finished 配对。"""
    _acc_or_404(aid)
    from datetime import datetime as _dt, timedelta as _td
    since = (_dt.now().astimezone() - _td(days=days)) if days else None
    return list_runs(aid, since=since, result=result, limit=limit)


@app.get("/api/accounts/{aid}/stats")
async def get_stats(aid: str, days: int = 7):
    """近 N 天按任务的成功率与平均耗时。"""
    _acc_or_404(aid)
    return daily_stats(aid, days=days)


@app.get("/api/accounts/{aid}/events")
async def get_events(aid:str, since:int=0, limit:int=500):
    con=sqlite3.connect(DB); cur=con.cursor()
    cur.execute("SELECT payload FROM events WHERE acc=? AND seq>? ORDER BY seq LIMIT ?", (aid, since, limit))
    rows=[json.loads(r[0]) for r in cur.fetchall()]
    con.close()
    return rows

@app.websocket("/api/stream")
async def stream(ws:WebSocket):
    await ws.accept()
    CLIENTS.append(ws)
    # snapshot
    await ws.send_json({"type":"snapshot","v":1,"server_time":now_iso(),
        # 契约 §4：snapshot 必须带**全量投影**，否则刷新后时间轴/统计/处方会丢。
        # 这里与 GET /api/accounts 用同一套字段，避免两处不一致。
        "accounts":[_snapshot_account(k, v) for k, v in ACCOUNTS.items()],
        "events":{},
        # 真实环境探测，不再硬编码（见 engine/env_probe.py）
        **ENV})
    try:
        while True:
            msg = await ws.receive_json()
            if msg.get("type")=="resync":
                await ws.send_json({"type":"pong"})
            elif msg.get("type")=="hello":
                pass
    except WebSocketDisconnect:
        pass
    finally:
        if ws in CLIENTS: CLIENTS.remove(ws)

# serve built frontend if present
# gateway/main.py -> 仓库根 = parents[1]
FRONT = Path(__file__).resolve().parents[1] / "web" / "dist"

_NOT_BUILT = {
    "status": "gateway ok, frontend not built",
    "hint": "web/dist 不存在：生产模式先执行 cd web && npm run build",
    "dev": "开发模式：./scripts/dev.sh 然后访问 http://localhost:3999/",
    "docs": "/docs",
}

if FRONT.exists():
    app.mount("/app", StaticFiles(directory=str(FRONT), html=True), name="app")
else:
    # 之前没构建时 /app 直接 404，没有任何解释 —— 用户会以为部署挂了。
    # 这里给一条可执行的提示（{rest:path} 接住所有子路径）。
    @app.get("/app")
    @app.get("/app/{rest:path}")
    async def app_not_built(rest: str = ""):
        return JSONResponse(status_code=503, content=_NOT_BUILT)

@app.get("/")
async def root():
    idx = FRONT / "index.html"
    if idx.exists(): return FileResponse(str(idx))
    # 保持 200：别把 "/" 变成 5xx 让健康检查误报；但把原因写清楚。
    return JSONResponse(content=_NOT_BUILT)

if __name__=="__main__":
    import uvicorn
    uvicorn.run("main:app", host="0.0.0.0", port=8765, reload=True)
