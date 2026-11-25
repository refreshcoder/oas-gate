import asyncio, json, time, uuid
from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse
from pathlib import Path

from engine.store import init_db, append_event, DB
from engine.tap import tail_loop
from engine.commands import IdempotencyStore, ActionDeduper, CommandError
from engine.proc import ProcManager
from engine.actions import plan as plan_action, PROCESS_ACTIONS, NON_EXECUTABLE
from engine.schema import build_form_schema, flatten as flatten_schema
from engine.hotload import push_to_oas, infer_types
from engine.history import list_runs, daily_stats
from engine.ai_orchestrator import AiOps, build_context
from engine.screens import collect_images
from fastapi import Header, Body, HTTPException
from pathlib import Path as _Path
import os as _os
import sqlite3

app = FastAPI(title="OAS Cockpit Gateway", version="0.1.0")
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])

# in-memory seq counters
SEQ = {"datengu":0, "xiaoA":0, "xiaoB":0}
TICK = {"n":37}
ACCOUNTS = {
  "datengu": {"id":"datengu","name":"大天狗","emu":"MuMu 12","state":"RUNNING"},
  "xiaoA": {"id":"xiaoA","name":"小号A","emu":"MuMu 12","state":"QUEUED"},
  "xiaoB": {"id":"xiaoB","name":"小号B","emu":"LDPlayer 9","state":"NEEDS_HUMAN"},
}
CLIENTS: list[WebSocket] = []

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
PROC = ProcManager(oas_root=_Path(_OAS_ROOT)) if _OAS_ROOT else None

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
USE_MOCK = _os.environ.get("OAS_MOCK", "0") == "1"


@app.on_event("shutdown")
async def shutdown():
    if PROC is not None:
        PROC.shutdown()


@app.on_event("startup")
async def startup():
    init_db()
    restore_seq()
    if USE_MOCK:
        asyncio.create_task(mock_event_loop())
    elif EVENT_ROOT is not None:
        print(f"[tap] tailing {EVENT_ROOT}")
        asyncio.create_task(tail_loop(EVENT_ROOT, on_tap_event))
    else:
        print("[tap] no OAS_EVENT_ROOT set and OAS_MOCK!=1 -> no events (idle)")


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
        rt["last_error"] = {"code": code, "hint": d.get("hint"), "actions": d.get("actions", [])}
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


# tap 上报的运行时投影（无 tap 数据时为空，前端回落 mock）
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


@app.get("/api/accounts")
async def list_accounts():
    out=[]
    for aid,a in ACCOUNTS.items():
        rt = _project(aid)
        out.append({**a, "state": a["state"], "last_seq": SEQ.get(aid, 0),
                    "current": rt["current"], "stats": rt["stats"],
                    "schedule": rt["schedule"], "queue": rt["queue"]})
    return out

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
        if how == "restart":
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
        "accounts":[{"id":k,"name":v["name"],"emu":v.get("emu",""),"state":v["state"],
                     "last_seq":SEQ[k],
                     # 契约 §4：snapshot 应带全量投影，否则刷新后时间轴/统计会丢
                     "current":_project(k)["current"],
                     "stats":_project(k)["stats"],
                     "schedule":_project(k)["schedule"],
                     "queue":_project(k)["queue"]} for k,v in ACCOUNTS.items()],
        "events":{}, "capabilities":["actions","config_write","screenshot"]})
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
FRONT = Path(__file__).parent.parent.parent / "oas-cockpit-web" / "dist"
if FRONT.exists():
    app.mount("/app", StaticFiles(directory=str(FRONT), html=True), name="app")

@app.get("/")
async def root():
    idx = FRONT / "index.html"
    if idx.exists(): return FileResponse(str(idx))
    return {"status":"gateway ok","docs":"/docs"}

if __name__=="__main__":
    import uvicorn
    uvicorn.run("main:app", host="0.0.0.0", port=8765, reload=True)
