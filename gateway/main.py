import asyncio, json, time, uuid
import subprocess
from fastapi import FastAPI, WebSocket, WebSocketDisconnect, Depends, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse
from pathlib import Path

from engine.store import init_db, append_event, DB, NDJSON_DIR
from engine.tap import tail_loop
from engine import retention
from engine import projection
from engine.commands import IdempotencyStore, ActionDeduper, CommandError
from engine.actions import plan as plan_action, PROCESS_ACTIONS, NON_EXECUTABLE
from engine.schema import build_form_schema, load_i18n
from engine.hotload import fetch_menu, fetch_args, set_arg, split_key, script_action
from engine.history import list_runs, daily_stats, day_start
from engine import notifications as NOTIF
from engine import env_probe
from engine import issue_text
from engine import error_policy as ERROR_POLICY
from engine import report as REPORT
from engine import tasks as TASKS
from engine import error_trace as ERROR_TRACE
from engine import account_flags as FLAGS
from engine import report_v2 as REPORT_V2
from engine import attribution
from engine.ai_orchestrator import AiOps, build_context, AI_COOLDOWN
from engine import ai_ops, ai_config
from engine import ui_learn as UI_LEARN
from engine import oas_service as OAS_SVC
from engine import oas_auto_update as OAS_AUTO
from engine.oas_supervisor import OasSupervisor
from engine import i18n as I18N
from engine.screens import collect_images, resolve_path, pick_images
from runner.api import router as RUNNER_ROUTER
from fastapi import Header, Body, HTTPException
from pathlib import Path as _Path
import os as _os
import sqlite3

app = FastAPI(title="OAS Cockpit Gateway", version="0.1.0")
app.include_router(RUNNER_ROUTER)


@app.exception_handler(ValueError)
async def _bad_request(_request, exc: ValueError):
    """非法分支名/remote/action 一律 400，而不是 500。"""
    return JSONResponse(status_code=400, content={"ok": False, "error": str(exc)})


_ALLOWED_ORIGINS = [
    x.strip() for x in _os.environ.get("OAS_ALLOWED_ORIGINS", "").split(",") if x.strip()
]
app.add_middleware(
    CORSMiddleware,
    allow_origins=_ALLOWED_ORIGINS,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Content-Type", "Idempotency-Key", "X-API-Token", "Authorization"],
)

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
        if name in ("template",) or name.startswith(("deploy", "meta_demon_state_")):
            continue
        # 不能只看文件名：OAS 会在 config/ 下写运行时状态（如 MetaDemon 的
        # meta_demon_state_<账号>.json），把它们当账号会在账号墙/日报里凭空多出
        # 两行「0 次任务」的假账号。真正的账号配置顶层一定有 script。
        try:
            conf = json.loads(fp.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001 - 坏 JSON 不该让整个发现流程失败
            continue
        if not isinstance(conf, dict) or not isinstance(conf.get("script"), dict):
            continue
        dev = (conf.get("script") or {}).get("device") or {}
        serial = dev.get("serial") or (dev.get("emulator") or {}).get("serial") or ""
        ACCOUNTS.setdefault(name, {
            "id": name, "name": name, "emu": serial or "未配置设备",
            "state": "IDLE",
        })
    for name in ACCOUNTS:
        ACCOUNTS[name]["interaction_paused"] = FLAGS.get(name)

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
    for aid in [*SEQ, GLOBAL_ACC]:
        cur.execute("SELECT COALESCE(MAX(seq),0) FROM events WHERE acc=?", (aid,))
        SEQ[aid] = cur.fetchone()[0]
    con.close()


def restore_runtime():
    """重启后从 DB 恢复最后一次调度投影。

    为什么需要：`RUNTIME` 是内存态，重启就空。而 tap 对 schedule 是按
    「指纹」去重的 —— 调度不变就不发新事件，可能几小时都没有。
    不恢复的话，重启后时间轴会一直空着，看起来像「任务全丢了」。

    只恢复 schedule（含 raw，day 在投影时实时算），不恢复 last_error：
    处方卡片应该反映**当前**故障，旧的错误挂在那里反而误导。
    """
    con = sqlite3.connect(DB); cur = con.cursor()
    for aid in ACCOUNTS:
        try:
            row = cur.execute(
                "SELECT payload FROM events WHERE acc=? AND type='schedule.changed' "
                "ORDER BY seq DESC LIMIT 1", (aid,)
            ).fetchone()
        except sqlite3.Error:
            break
        if not row:
            continue
        try:
            d = json.loads(row[0]).get("data") or {}
        except Exception:  # noqa: BLE001
            continue
        if isinstance(d, dict) and d:
            rt = _project(aid)
            rt["schedule_raw"] = d
            rt["schedule"] = projection.project_schedule(d)
    con.close()

EVENT_ROOT = _Path(_os.environ.get("OAS_EVENT_ROOT", "")) if _os.environ.get("OAS_EVENT_ROOT") else None
# 执行面：gateway 不再自己拉起「每账号一个脚本进程」。
# 账号启停一律走 OAS server 的 HTTP API；单容器模式下 OAS server 本身由
# SUPERVISOR 托管。这样不会出现宿主进程和容器内同名账号抢模拟器。
_OAS_ROOT = _os.environ.get("OAS_ROOT")
GLOBAL_ACC = "__oas__"
_OAS_ENABLED = _os.environ.get("OAS_ENABLED", "1") != "0"


def _mask_oas_env(env: dict) -> dict:
    """Hide legacy OAS controls when OAS is not running.

    Runner uses its own /api/runner/* control plane; exposing old OAS
    start/restart/config capabilities while OAS_ENABLED=0 would let the UI
    present dead or bypass controls.
    """
    if _OAS_ENABLED:
        return env
    out = dict(env or {})
    hidden = {"process", "config_write", "accounts_create",
              "config_hotload", "screenshot"}
    out["capabilities"] = [c for c in (out.get("capabilities") or []) if c not in hidden]
    out["oas_enabled"] = False
    return out


@app.middleware("http")
async def _legacy_oas_write_guard(request: Request, call_next):
    if (not _OAS_ENABLED and request.method not in ("GET", "HEAD", "OPTIONS")
            and request.url.path.startswith((
                "/api/accounts", "/api/oas", "/api/service",
                "/api/scheduler", "/api/ai"))):
        return JSONResponse(status_code=503, content={
            "detail": {
                "code": "OAS_DISABLED",
                "message": "OAS 已禁用；请使用 /api/runner/* 控制面",
            }
        })
    return await call_next(request)

# 单容器模式：OAS server 由 gateway 自己托管（不依赖 docker）
SUPERVISOR = None
if _OAS_ROOT and _os.environ.get("OAS_SUPERVISED") == "1":
    SUPERVISOR = OasSupervisor(
        _OAS_ROOT,
        python=_os.environ.get("OAS_PYTHON") or "python3",
        host=_os.environ.get("OAS_WEB_HOST") or "127.0.0.1",
        port=int(_os.environ.get("OAS_WEB_PORT") or 22267),
        accounts=(_os.environ.get("OAS_ACCOUNTS") or "LEVEL MAVEL").split(),
        tap_dir=_os.environ.get("OAS_TAP_DIR") or None,
        repo_url=_os.environ.get("OAS_REPO_URL") or "",
        repo_branch=_os.environ.get("OAS_REPO_BRANCH") or "local-patches",
    )

# 配置页的数据源：OAS 自己的活模型（OAS_SERVER_URL）。字段、当前值、中文标签全来自它。
# 仓库里的 module/config/argument/args.json 是旧任务集的构建产物，已经不用了
# （详见 engine/schema.py 顶部的说明）。
OAS_SERVER = _os.environ.get("OAS_SERVER_URL", "")
# 中文标签（Qt TS）：OAS 换语言文件时按 mtime 自动失效。
I18N_XML = (_Path(_OAS_ROOT) / "module/config/i18n/zh_CN.xml") if _OAS_ROOT else None
I18N.set_oas_i18n(I18N_XML)

# AI 托管：默认 report（只给建议不执行）。需 AI_API_KEY + AI_MODE=auto 才自动执行。
# 初始值来自 gateway/ai-settings.json（没有就用环境变量），面板保存后热更新
_AI_CFG = ai_config.load()
_AUTO_LEARN = bool(_AI_CFG.get("auto_learn", True))
AI = AiOps(
    api_key=_AI_CFG["api_key"],
    model=_AI_CFG["model"],
    mode=_AI_CFG["mode"],
    daily_limit=_AI_CFG["daily_limit"],
    base_url=_AI_CFG["base_url"],
    persist=True,
)


@app.on_event("shutdown")
async def shutdown():
    if SUPERVISOR is not None:
        SUPERVISOR.shutdown()


@app.on_event("startup")
async def startup():
    global ENV
    init_db()
    discover_accounts()
    # 单容器：先把 OAS server 拉起来，再探测能力；否则启动瞬间会误判为
    # “OAS 不可达”，前端把开始/启停按钮全隐藏。
    if SUPERVISOR is not None:
        ok, msg = await asyncio.to_thread(SUPERVISOR.start)
        print(f"[oas-supervisor] start: {ok} {msg}", flush=True)
        ready = await asyncio.to_thread(SUPERVISOR.wait_ready, 30.0)
        print(f"[oas-supervisor] ready: {ready}", flush=True)
        env_probe.reset_cache()

    # 探测本机能力：界面据此隐藏不可用按钮
    ENV = env_probe.probe(_OAS_ROOT, _os.environ.get("OAS_PYTHON") or "python3",
                          OAS_SERVER, _os.environ.get("OAS_EVENT_ROOT"))
    ENV = _mask_oas_env(ENV)
    print(f"[env] capabilities = {ENV.get('capabilities')}", flush=True)
    restore_seq()
    restore_runtime()
    if _OAS_ENABLED:
        # 进程状态对账：重启后 tap 不会重发 state.changed，先查一次 OAS 再定期同步
        asyncio.create_task(_state_sync_loop())
        try:
            await _sync_states_once()
        except Exception:  # noqa: BLE001
            pass
        if EVENT_ROOT is not None:
            print(f"[tap] tailing {EVENT_ROOT}", flush=True)
            asyncio.create_task(tail_loop(
                EVENT_ROOT, on_tap_event,
                start_at_end=_os.environ.get("OAS_TAP_START_AT_END") == "1"))
        else:
            print("[tap] 未设置 OAS_EVENT_ROOT -> 不读事件（界面保持空）", flush=True)
    else:
        print("[oas] disabled by OAS_ENABLED=0; legacy OAS loops skipped", flush=True)

    # 事件留存：定期清理过期 NDJSON + DB 行（TASKS.md 承诺但一直没实现）。
    # 两个根都清：tap 的权威事件目录 + gateway 自己的镜像目录。
    print(f"[retention] 保留 {RETENTION_DAYS} 天（OAS_RETENTION_DAYS 可调）", flush=True)
    asyncio.create_task(retention.retention_loop(
        roots=[p for p in (EVENT_ROOT, NDJSON_DIR) if p is not None],
        db_path=DB,
        days=RETENTION_DAYS,
    ))
    print("[report] v2 日报定时 00:05 Asia/Shanghai", flush=True)
    asyncio.create_task(REPORT_V2.schedule_loop(lambda: list(ACCOUNTS)))
    if _OAS_ENABLED:
        asyncio.create_task(_oas_auto_update_loop())
    if SUPERVISOR is not None:
        asyncio.create_task(_oas_supervisor_watch_loop())


async def _oas_supervisor_watch_loop():
    """OAS server 异常退出时自动拉起；用户主动 stop 的状态不处理。"""
    fails = 0
    while True:
        await asyncio.sleep(15)
        if SUPERVISOR is None:
            continue
        try:
            st = await asyncio.to_thread(SUPERVISOR.status)
        except Exception:  # noqa: BLE001
            continue
        if st.get("status") != "exited":
            fails = 0
            continue
        fails += 1
        if fails > 3:
            continue
        delay = min(60, 5 * (2 ** (fails - 1)))
        await asyncio.sleep(delay)
        try:
            ok, msg = await asyncio.to_thread(SUPERVISOR.start)
            print(f"[oas-supervisor] auto restart #{fails}: {ok} {msg}", flush=True)
            if ok:
                ready = await asyncio.to_thread(SUPERVISOR.wait_ready, 30.0)
                env_probe.reset_cache()
                if ready:
                    fails = 0
        except Exception as e:  # noqa: BLE001
            print(f"[oas-supervisor] auto restart failed: {e}", flush=True)


def _account_serial(acc: str) -> str:
    """读取该账号配置里的模拟器 serial。"""
    if not _OAS_ROOT:
        return ""
    try:
        data = json.loads((_Path(_OAS_ROOT) / "config" / f"{acc}.json").read_text(encoding="utf-8"))
        return str(((data.get("script") or {}).get("device") or {}).get("serial") or "")
    except Exception:  # noqa: BLE001
        return ""


def _adb_restart_game(acc: str) -> tuple[bool, str]:
    """只在 ADB 层重启游戏客户端；不碰 OAS 配置。"""
    serial = _account_serial(acc)
    if not serial:
        return False, "账号配置里没有模拟器 serial"
    pkg = "com.netease.onmyoji"
    try:
        stop = subprocess.run(["adb", "-s", serial, "shell", "am", "force-stop", pkg],
                              capture_output=True, text=True, timeout=15)
        launch = subprocess.run(["adb", "-s", serial, "shell", "monkey",
                                 "-p", pkg, "-c", "android.intent.category.LAUNCHER", "1"],
                                capture_output=True, text=True, timeout=20)
        if launch.returncode != 0:
            return False, (launch.stderr or launch.stdout or "adb launch failed")[:200]
        return True, f"adb {serial}: {pkg} restarted"
    except subprocess.TimeoutExpired:
        return False, "adb restart timeout"
    except Exception as e:  # noqa: BLE001
        return False, f"{type(e).__name__}: {e}"


async def _restart_oas_account(acc: str) -> tuple[bool, str]:
    """只重启该账号的 OAS 脚本进程，不碰其他账号。"""
    if not OAS_SERVER:
        return False, "OAS_SERVER_URL 未设置"
    try:
        await asyncio.to_thread(script_action, OAS_SERVER, acc, "stop")
        await asyncio.sleep(0.8)
        ok, msg = await asyncio.to_thread(script_action, OAS_SERVER, acc, "start")
        return bool(ok), msg if not ok else f"OAS config {acc} restarted"
    except Exception as e:  # noqa: BLE001
        return False, f"{type(e).__name__}: {e}"


async def _verify_repair(acc: str, fingerprint: str, before_at: str) -> tuple[bool, str]:
    """修复后留一段观察窗；同 fingerprint 再次出现即视为失败。"""
    try:
        seconds = max(1, min(300, int(_os.environ.get("OAS_REPAIR_VERIFY_SECONDS", "30"))))
    except ValueError:
        seconds = 30
    await asyncio.sleep(seconds)
    le = _project(acc).get("last_error") or {}
    if le.get("fingerprint") != fingerprint:
        return True, f"观察 {seconds}s，错误已消失"
    now_at = str(le.get("at") or "")
    if now_at and now_at != str(before_at or ""):
        return False, f"修复后 {seconds}s 内再次出现相同错误"
    return True, f"观察 {seconds}s，未再次出现相同错误"


async def _set_handling(acc: str, fingerprint: str, stage: str, progress: float, *,
                       source: str = "gateway", detail: str = "", active: bool = True,
                       channel: str = "") -> None:
    """给当前错误写一条可持久化的处理阶段，并广播给卡片/详情。"""
    rt = _project(acc)
    le = rt.get("last_error") or {}
    if le.get("fingerprint") != fingerprint:
        return
    old = dict(le.get("handling") or {})
    now = now_iso()
    h = {
        **old,
        "active": bool(active),
        "stage": stage,
        "progress": max(0.0, min(1.0, float(progress))),
        "source": source,
        "detail": str(detail or "")[:300],
        "channel": channel or old.get("channel") or "",
        "started_at": old.get("started_at") or now,
        "updated_at": now,
    }
    le["handling"] = h
    rt["last_error"] = le
    await _publish(acc, _emit_synthetic(acc, "error.handling", {
        "code": le.get("code"), "hint": le.get("hint"),
        "fingerprint": fingerprint, **h,
    }))


async def _auto_repair(acc: str, code: str, hint: str, fingerprint: str):
    """按错误分级自动修复，验证后再标记 fixed。"""
    rt = _project(acc)
    le = rt.get("last_error") or {}
    if le.get("fingerprint") != fingerprint:
        return
    if ACCOUNTS.get(acc, {}).get("interaction_paused"):
        return
    if le.get("repair", {}).get("status") in ("repairing", "verifying", "fixed"):
        return
    before_at = str(le.get("at") or "")
    domain = ERROR_POLICY.classify(code, hint)
    channel = ERROR_POLICY.repair_channel(domain)
    if not channel:
        le["domain"] = domain
        return
    repair = {"channel": channel, "domain": domain, "status": "repairing",
              "at": now_iso(), "detail": ""}
    le["repair"] = repair
    rt["last_error"] = le
    await _set_handling(acc, fingerprint, "repairing", 0.35,
                        channel=channel, detail="正在执行自动修复")
    await _publish(acc, _emit_synthetic(acc, "error.repair", {
        "code": code, "hint": hint, "fingerprint": fingerprint,
        **repair,
    }))
    if channel == "adb_restart_game":
        ok, detail = await asyncio.to_thread(_adb_restart_game, acc)
        # 游戏客户端重启后，如果 OAS 进程已经退出，只拉起该账号的脚本
        if ok:
            st = await _oas_state(acc)
            if st != "RUNNING" and OAS_SERVER:
                await asyncio.to_thread(script_action, OAS_SERVER, acc, "start")
    else:
        ok, detail = await _restart_oas_account(acc)
    if ok:
        # 命令成功只代表“已尝试”，必须观察一段窗口才允许标 fixed。
        pending = {**repair, "status": "verifying",
                   "detail": f"等待 {_os.environ.get('OAS_REPAIR_VERIFY_SECONDS', '30')}s 观察"}
        rt0 = _project(acc)
        le0 = rt0.get("last_error") or {}
        if le0.get("fingerprint") == fingerprint:
            le0["repair"] = pending
            rt0["last_error"] = le0
        await _set_handling(acc, fingerprint, "verifying", 0.75,
                            channel=channel, detail="等待观察窗口")
        await _publish(acc, _emit_synthetic(acc, "error.repair", {
            "code": code, "hint": hint, "fingerprint": fingerprint,
            "channel": pending.get("channel"), "domain": pending.get("domain"),
            "status": "verifying", "detail": pending.get("detail"),
        }))
        ok, detail = await _verify_repair(acc, fingerprint, before_at)
    rt = _project(acc)
    le = rt.get("last_error") or {}
    if le.get("fingerprint") == fingerprint:
        le["repair"] = {**repair, "status": "fixed" if ok else "failed", "detail": detail[:300]}
        rt["last_error"] = le
        await _set_handling(acc, fingerprint, "fixed" if ok else "failed", 1.0,
                            channel=channel, active=False, detail=detail[:300])
        if ok:
            rt["last_repair"] = le["repair"]
            # 自动修复成功后不要继续把人挡在 NEEDS_HUMAN；让账号回到调度循环。
            if ACCOUNTS.get(acc, {}).get("state") == "NEEDS_HUMAN":
                prev_state = ACCOUNTS[acc]["state"]
                ACCOUNTS[acc]["state"] = "RUNNING"
                await _publish(acc, _emit_synthetic(acc, "state.changed", {
                    "from": prev_state, "to": "RUNNING", "by": "gateway",
                    "reason": f"自动修复：{le['repair'].get('channel')}",
                }))
        await _publish(acc, _emit_synthetic(acc, "error.repair", {
            "code": code, "hint": hint, "fingerprint": fingerprint,
            **le["repair"],
        }))


def _known_account_id(acc: str) -> bool:
    if acc == GLOBAL_ACC:
        return True
    if acc in ACCOUNTS:
        return True
    if not _OAS_ROOT:
        return False
    try:
        return (_Path(_OAS_ROOT) / "config" / f"{acc}.json").is_file()
    except Exception:  # noqa: BLE001
        return False


async def on_tap_event(acc: str, evt: dict):
    """tap 产出的事件：入 DB + 广播。"""
    # [bold]/[red] 这类 Rich 样式标签曾被误当账号；没有配置文件的一律丢弃。
    if not _known_account_id(acc):
        return
    seq = evt.get("seq")
    if isinstance(seq, int):
        SEQ[acc] = max(SEQ.get(acc, 0), seq)
    append_event(acc, evt)
    rt = _project(acc)
    t = evt.get("type"); d = evt.get("data") or {}
    # 启动时的重放：只补「今日完成」计数，其余投影一律跳过。
    # 否则网关一重启，几小时前的错误/状态/当前任务就会重新挂到界面上。
    if _is_replay(evt):
        if t == "task.finished" and str(evt.get("ts") or "")[:10] == now_iso()[:10]:
            _count_finished(rt, d)
        return
    # 父进程/全局事件只进事件库和 OAS 全局错误流，绝不关联到配置。
    if acc == GLOBAL_ACC:
        return
    # 事件里的 task 是 OAS 原始名（Orochi/WantedQuests），界面要显示中文；
    # 在这里补 task_label，日志/时间轴/处方卡片就能一致地显示中文。
    if isinstance(d, dict) and d.get("task") and not d.get("task_label"):
        d["task_label"] = I18N.tr_text(str(d["task"]))
    # schedule.changed 里的 pending/waiting 是 {name,next_run}，没有 label；
    # 前端会直接用它重建时间轴，必须在这里补中文，否则时间轴退回英文任务名。
    if t == "schedule.changed" and isinstance(d, dict):
        def _label(item):
            if isinstance(item, dict) and item.get("name") and not item.get("label"):
                item["label"] = I18N.tr_text(str(item["name"]))
        _label(d.get("running"))
        for key in ("pending", "waiting"):
            for item in d.get(key) or []:
                _label(item)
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
        fp = ERROR_POLICY.fingerprint(code, d.get("hint") or prev.get("hint"))
        same = bool(prev.get("fingerprint") == fp)
        repeat = int(prev.get("repeat") or 0) + 1 if same else 1
        merged = dict(prev)
        merged.update({
            "code": code,
            "hint": d.get("hint") or prev.get("hint"),
            "actions": d.get("actions") or prev.get("actions") or [],
            "screen_dir": d.get("screen_dir") or prev.get("screen_dir"),
            "task": d.get("task") or prev.get("task"),
            "times": d.get("times") or prev.get("times"),
            "at": evt.get("ts"),
            "fingerprint": fp,
            "domain": ERROR_POLICY.classify(code, d.get("hint") or prev.get("hint")),
            "repeat": repeat,
        })
        if not same:
            merged.pop("repair", None)
        domain = ERROR_POLICY.classify(code, d.get("hint") or prev.get("hint"))
        channel = ERROR_POLICY.repair_channel(domain)
        paused = bool(ACCOUNTS.get(acc, {}).get("interaction_paused"))
        if paused:
            channel = None
        if channel:
            ts = evt.get("ts") or now_iso()
            merged["handling"] = {
                "active": True, "stage": "detected", "progress": 0.05,
                "source": "gateway", "detail": "检测到错误，准备处理",
                "channel": channel, "started_at": ts, "updated_at": ts,
            }
        else:
            merged.pop("handling", None)
        d["fingerprint"] = fp
        rt["last_error"] = merged
        if channel:
            await _set_handling(acc, fp, "detected", 0.05,
                                channel=channel, detail="检测到错误，准备处理")
        # 先做分级自动修复；暂停交互时只记录，不执行任何自动动作。
        if paused:
            ai_repeat = AI.record_failure(acc, fp)
            return
        asyncio.create_task(_auto_repair(acc, code, d.get("hint") or "", fp))
        # AI 托管：同一原因（指纹）反复出现才触发
        ai_repeat = AI.record_failure(acc, fp)
        should, why = AI.should_trigger(acc, fp)
        if (code == "UNKNOWN_SCREEN" and _AUTO_LEARN
                and ai_repeat >= ai_ops.SELF_HEAL_THRESHOLD and AI.enabled):
            # 未知界面优先「学模板」：学成了 OAS 自己就能关，比让 AI skip 更好。
            if _ui_learn_due(acc, code):
                asyncio.create_task(_learn_ui_then_ai(acc, code, d, ai_repeat, should))
            elif should:
                AI.mark_triggered(acc, code)
                asyncio.create_task(_ai_takeover(acc, code, d, ai_repeat))
        elif should:
            AI.mark_triggered(acc, code)
            asyncio.create_task(_ai_takeover(acc, code, d, ai_repeat))
    elif t == "log":
        logs = rt.setdefault("recent_logs", [])
        logs.append({"level": d.get("level"), "text": d.get("text", "")})
        del logs[:-40]
    elif t == "device.state":
        # 设备健康信号（tap 侧已节流）。只存"最后一次"和"最近发生时间"，
        # 不做窗口统计 —— 窗口在 projection.health() 里按需算，避免这里堆积状态。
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
        await _mark_running(acc, f"任务 {d.get('task') or ''} 已开始")
    elif t == "task.step":
        # tap 的 step 可能不带 progress，保留上一次的进度
        rt["current"] = {"task": rt["current"].get("task"), "step": d.get("step", ""),
                         "progress": d.get("progress", rt["current"].get("progress", 0.0))}
        await _mark_running(acc, "任务进行中")
    elif t == "task.finished":
        _count_finished(rt, d)  # 仅用于重放兜底；界面展示已改为 history.daily_stats
        # 任务结束了就得回到「空闲」。以前这里只加计数、不清 current，
        # 结果引擎早就闲在庭院了，界面还一直挂着最后一个任务（Restart / 收获）。
        rt["current"] = {"task": "—", "step": "空闲 · 等待下一次调度", "progress": 0.0}
        if d.get("result") == "ok":
            # 又能跑通了：处方卡片要反映**当前**故障，不能挂着几小时前的
            rt.pop("last_error", None)
    elif t == "schedule.changed":
        rt["schedule_raw"] = d
        rt["schedule"] = projection.project_schedule(d)
    await broadcast({"type": "event", "event": evt})


# tap 上报的运行时投影（无 tap 数据时为空）
RUNTIME: dict[str, dict] = {}

# 本次 gateway 启动时刻。早于它的事件 = 启动时从 NDJSON 重放出来的旧事。
_BOOT_ISO = now_iso()


def _is_replay(evt: dict) -> bool:
    """事件比本次启动还早 = 重放，不是刚发生的事。

    为什么必须区分：`tail_loop` 每次启动都从文件头读，于是几小时前的
    GAME_CRASHED / NEEDS_HUMAN / 「Restart·收获」会被当成当前状态重新投影，
    界面就永远停在那上面 —— 实测就是这个现象。
    """
    ts = str(evt.get("ts") or "")
    return bool(ts) and ts < _BOOT_ISO


def _count_finished(rt: dict, d: dict) -> None:
    rt["stats"]["done"] = rt["stats"].get("done", 0) + 1
    if d.get("result") == "ok":
        rt["stats"]["ok"] = rt["stats"].get("ok", 0) + 1
    elif d.get("result") == "fail":
        rt["stats"]["fail"] = rt["stats"].get("fail", 0) + 1


async def _oas_state(acc: str) -> str | None:
    """向 OAS 的 /ws/{acc} 询问进程状态（0=INACTIVE, 1=RUNNING, 2=WARNING, 3=UPDATING）。

    tap 的 state.changed 是边沿事件：网关重启后 OAS 不会重发，所有账号就会停在
    默认的 IDLE。LEVEL 明明进程在跑、只是等下一次调度，却被显示成「空闲」，
    和 MAVEL 的「待命」对不上。这里主动查一次，之后每分钟对账。
    """
    if not OAS_SERVER:
        return None
    try:
        import websockets
        base = OAS_SERVER.rstrip("/")
        url = base.replace("http://", "ws://").replace("https://", "wss://") + f"/ws/{acc}"
        async with websockets.connect(url, open_timeout=3, close_timeout=1) as ws:
            raw = await asyncio.wait_for(ws.recv(), timeout=3)
        st = json.loads(raw).get("state")
        if st == 0:
            return "IDLE"
        if st in (1, 2, 3):
            return "RUNNING"
        return None
    except Exception:  # noqa: BLE001 - OAS 不在线/账号不存在都不影响主流程
        return None


async def _sync_states_once():
    for aid in list(ACCOUNTS):
        st = await _oas_state(aid)
        if not st:
            continue
        cur = ACCOUNTS[aid].get("state") or "IDLE"
        # NEEDS_HUMAN / QUEUED 由事件驱动，别被进程状态覆盖
        if cur in ("IDLE", "RUNNING") and st != cur:
            ACCOUNTS[aid]["state"] = st
            ev = _emit_synthetic(aid, "state.changed",
                                 {"from": cur, "to": st, "by": "gateway",
                                  "reason": "OAS 进程状态同步"})
            await _publish(aid, ev)


async def _oas_auto_update_loop():
    """每天在设定时间窗口内、账号空闲时自动更新 OAS + 本地补丁。"""
    from datetime import datetime as _dt, time as _time
    from zoneinfo import ZoneInfo
    while True:
        try:
            cfg = OAS_AUTO.load_settings()
            if cfg.get("enabled") and _OAS_ROOT:
                tz = ZoneInfo(_os.environ.get("OAS_TZ", "Asia/Shanghai"))
                now = _dt.now(tz)
                hh, mm = (int(x) for x in str(cfg.get("at") or "05:20").split(":")[:2])
                start = now.replace(hour=hh, minute=mm, second=0, microsecond=0)
                end = start.replace(hour=min(23, hh + 2))
                last = OAS_AUTO.load_last() or {}
                last_at = str(last.get("at") or "")
                already = last_at[:10] == now.strftime("%Y-%m-%d")
                if start <= now <= end and not already:
                    if not _accounts_idle():
                        await asyncio.sleep(300)
                        continue
                    res = await asyncio.to_thread(
                        OAS_AUTO.run, root=_OAS_ROOT,
                        remote=str(cfg.get("remote") or "upstream"),
                        branch=str(cfg.get("branch") or "dev"),
                        restart_fn=(SUPERVISOR.restart if SUPERVISOR is not None else None),
                        health_fn=lambda: OAS_SVC.oas_healthy(OAS_SERVER, timeout=90),
                    )
                    print(f"[oas-auto-update] {res.get('ok')} {res.get('message') or res.get('error')}",
                          flush=True)
        except Exception as e:  # noqa: BLE001
            print(f"[oas-auto-update] loop error: {type(e).__name__}: {e}", flush=True)
        await asyncio.sleep(300)


async def _state_sync_loop():
    while True:
        await asyncio.sleep(60)
        try:
            await _sync_states_once()
        except Exception:  # noqa: BLE001
            pass


_UI_LEARN_AT: dict[tuple[str, str], float] = {}


def _ui_learn_due(acc: str, code: str, cooldown: float = 600.0) -> bool:
    """同一 (账号, 错误码) 10 分钟内只自动学一次，避免反复调模型。"""
    now = time.time()
    last = _UI_LEARN_AT.get((acc, code), 0.0)
    if now - last < cooldown:
        return False
    _UI_LEARN_AT[(acc, code)] = now
    return True


async def _learn_ui_then_ai(acc: str, code: str, evt_data: dict, repeat: int, should_ai: bool):
    """先尝试从截图学一个关闭按钮模板；失败才退回原来的 AI 决策。"""
    if not _OAS_ROOT or not AI.api_key:
        return
    try:
        res = await asyncio.to_thread(
            UI_LEARN.learn, acc, _OAS_ROOT,
            api_key=AI.api_key, model=AI.model, base_url=AI.base_url,
            screen_dir=(evt_data or {}).get("screen_dir"),
        )
    except Exception as e:  # noqa: BLE001
        res = {"ok": False, "error": f"{type(e).__name__}: {e}"}
    ev = _emit_synthetic(acc, "ui.learned", {
        "ok": bool(res.get("ok")),
        "auto": True,
        "template": res.get("template"),
        "label": res.get("label"),
        "confidence": res.get("confidence"),
        "error": res.get("error"),
    })
    await _publish(acc, ev)
    if not res.get("ok") and should_ai:
        AI.mark_triggered(acc, code)
        await _ai_takeover(acc, code, evt_data, repeat)


async def _mark_running(acc: str, reason: str):
    """引擎在干活 = 它不是卡在等人。

    NEEDS_HUMAN 一旦被置上就没有回头路（OAS 不一定会再发一个 RUNNING 的
    state.changed），于是任务一路跑完、界面还红着。这里用「任务开始/推进」
    这个铁证把状态拉回 RUNNING。
    """
    a = ACCOUNTS.setdefault(acc, {"id": acc, "name": acc, "emu": "", "state": "IDLE"})
    if a.get("state") in ("RUNNING", "PREPARING"):
        return
    prev = a.get("state") or "IDLE"
    trs = _project(acc).setdefault("transitions", [])
    trs.append({"t": now_iso()[11:19], "from": prev, "to": "RUNNING",
                "by": "engine", "why": reason})
    del trs[:-5]
    a["state"] = "RUNNING"
    ev = _emit_synthetic(acc, "state.changed",
                         {"from": prev, "to": "RUNNING", "by": "engine", "reason": reason})
    await _publish(acc, ev)


def _project(acc: str) -> dict:
    return RUNTIME.setdefault(acc, {"current": {"task": "—", "step": "等待事件", "progress": 0.0},
                                    "stats": {"done": 0, "ok": 0, "fail": 0, "avg": "—"},
                                    "schedule": [], "queue": []})


async def _ai_repair_action(acc: str, channel: str, fingerprint: str) -> dict:
    """AI 选择的分级修复渠道，复用与自动修复相同的执行/观察逻辑。"""
    rt = _project(acc)
    le = rt.get("last_error") or {}
    before_at = str(le.get("at") or "")
    repair = {"channel": channel, "domain": ERROR_POLICY.classify(
        le.get("code"), le.get("hint")), "status": "repairing", "at": now_iso(),
        "detail": "", "by": "ai"}
    if le.get("fingerprint") == fingerprint:
        le["repair"] = repair
        rt["last_error"] = le
    await _set_handling(acc, fingerprint, "ai_repairing", 0.7, source="ai",
                        channel=channel, detail="AI 正在执行修复")
    await _publish(acc, _emit_synthetic(acc, "error.repair", {
        "code": le.get("code"), "hint": le.get("hint"),
        "fingerprint": fingerprint, **repair,
    }))
    if channel == "adb_restart_game":
        ok, detail = await asyncio.to_thread(_adb_restart_game, acc)
    elif channel == "oas_restart":
        ok, detail = await _restart_oas_account(acc)
    else:
        return {"ok": False, "action": channel, "detail": "未知修复渠道"}
    if ok:
        r2 = _project(acc); l2 = r2.get("last_error") or {}
        if l2.get("fingerprint") == fingerprint:
            l2["repair"] = {**repair, "status": "verifying",
                            "detail": f"AI 修复后观察 {_os.environ.get('OAS_REPAIR_VERIFY_SECONDS', '30')}s"}
            r2["last_error"] = l2
        await _set_handling(acc, fingerprint, "ai_verifying", 0.88, source="ai",
                            channel=channel, detail="AI 修复后等待观察")
        await _publish(acc, _emit_synthetic(acc, "error.repair", {
            "code": le.get("code"), "hint": le.get("hint"),
            "fingerprint": fingerprint, "status": "verifying",
            "channel": channel, "by": "ai", "detail": "等待观察",
        }))
        ok, detail = await _verify_repair(acc, fingerprint, before_at)
    r3 = _project(acc); l3 = r3.get("last_error") or {}
    if l3.get("fingerprint") == fingerprint:
        l3["repair"] = {**repair, "status": "fixed" if ok else "failed",
                        "detail": str(detail)[:300], "by": "ai"}
        r3["last_error"] = l3
    await _set_handling(acc, fingerprint, "ai_fixed" if ok else "ai_failed", 1.0,
                        source="ai", channel=channel, active=False,
                        detail=str(detail)[:300])
    if ok and ACCOUNTS.get(acc, {}).get("state") == "NEEDS_HUMAN":
        prev_state = ACCOUNTS[acc]["state"]
        ACCOUNTS[acc]["state"] = "RUNNING"
        await _publish(acc, _emit_synthetic(acc, "state.changed", {
            "from": prev_state, "to": "RUNNING", "by": "ai",
            "reason": f"AI 修复：{channel}",
        }))
    await _publish(acc, _emit_synthetic(acc, "error.repair", {
        "code": le.get("code"), "hint": le.get("hint"),
        "fingerprint": fingerprint, "channel": channel, "by": "ai",
        "status": "fixed" if ok else "failed", "detail": str(detail)[:300],
    }))
    return {"ok": bool(ok), "action": channel, "detail": detail}


async def _ai_takeover(acc: str, code: str, evt_data: dict, repeat: int):
    if ACCOUNTS.get(acc, {}).get("interaction_paused"):
        return
    """AI 托管：判定 -> 报告或执行 -> 失败退回人工。

    额度在这里扣（不是在 should_trigger 里），保证"判定了才算用掉"。
    """
    a = ACCOUNTS.get(acc) or {"name": acc, "state": "IDLE"}
    if not AI.consume_quota(acc):
        return
    rt = _project(acc)
    recent = [l.get("text", "") for l in (rt.get("recent_logs") or [])][-12:]
    # 全局只读上下文：跨账号看到整个 OASGate，而不是只盯着当前配置。
    global_accounts = []
    global_errors = []
    for aid in ACCOUNTS:
        ar = _project(aid)
        le = ar.get("last_error") or {}
        global_accounts.append({
            "id": aid,
            "state": ACCOUNTS.get(aid, {}).get("state"),
            "task": (ar.get("current") or {}).get("task"),
            "last_error": {"code": le.get("code"), "hint": le.get("hint")} if le else {},
        })
        if le.get("code"):
            global_errors.append({"acc": aid, "code": le.get("code"),
                                  "hint": le.get("hint") or ""})
    ctx = build_context(acc, a.get("name", acc), evt_data, repeat,
                        a.get("state", "IDLE"), rt["current"].get("task"), recent,
                        {"accounts": global_accounts, "recent_errors": global_errors})
    ctx["actions"] = AI.allowed_actions(ctx)
    ctx["fingerprint"] = evt_data.get("fingerprint") or ctx.get("fingerprint") or code
    await _set_handling(acc, ctx["fingerprint"], "ai_deciding", 0.55,
                        source="ai", detail="AI 正在分析错误")
    # 截图惰性加载：默认**不读盘**，只有 AI 两轮判定认为"文本不够"时才拉图。
    # 这样纯文本能解决的情况完全不产生图片成本。
    oas_root = _Path(_OAS_ROOT) if _OAS_ROOT else None
    screen_dir = evt_data.get("screen_dir")

    def _images_provider():
        return collect_images(screen_dir, oas_root)

    decision = await asyncio.to_thread(AI.decide, ctx, None, _images_provider)
    ctx["image_count"] = decision.meta.get("images", 0)

    # 无论成败都发一条 ai.decision 事件，让界面能看到"AI 想了什么"
    AI.record_decision(acc=acc, code=code, fingerprint=ctx.get("fingerprint") or code,
                       action=decision.action, confidence=decision.confidence,
                       mode=AI.mode, stage=decision.meta.get("stage", "text"),
                       images=decision.meta.get("images", 0), executed=False,
                       result=decision.reason, error=decision.error)
    evt = _emit_synthetic(acc, "ai.decision", {
        **decision.to_event_data(),
        "mode": AI.mode,
        "code": code,
        "fingerprint": ctx.get("fingerprint") or code,
        "repeat": repeat,
        "images": decision.meta.get("images", 0),
        "stage": decision.meta.get("stage", "text"),
        "vision_reason": decision.meta.get("vision_reason", ""),
        "screen_dir": screen_dir,
    })
    await _publish(acc, evt)

    if not decision.ok:
        # 三条失败路径（超时/超额度/给不出合法动作）统一退回人工
        await _set_handling(acc, ctx.get("fingerprint") or code, "ai_failed", 1.0,
                            source="ai", active=False,
                            detail=decision.error or decision.reason)
        await _ensure_needs_human(acc, f"AI 无法处理：{decision.error or decision.reason}")
        return

    if AI.mode != "auto":
        await _set_handling(acc, ctx.get("fingerprint") or code, "ai_report", 1.0,
                            source="ai", active=False,
                            detail="AI 仅报告，未自动执行")
        return

    if AI.mode == "auto" and decision.action:
        # 低置信度不自动执行；尤其是重启类动作。
        min_conf = AI.auto_min_confidence
        if decision.action in ("adb_restart_game", "oas_restart"):
            min_conf = max(min_conf, 0.85)
        if decision.confidence < min_conf:
            AI.record_decision(acc=acc, code=code,
                               fingerprint=ctx.get("fingerprint") or code,
                               action=decision.action, confidence=decision.confidence,
                               mode=AI.mode, stage=decision.meta.get("stage", "text"),
                               images=decision.meta.get("images", 0), executed=False,
                               result=decision.reason, error="low_confidence")
            await _set_handling(acc, ctx.get("fingerprint") or code, "ai_skipped", 1.0,
                                source="ai", active=False,
                                detail=f"置信度 {decision.confidence:.2f} < {min_conf:.2f}，未执行")
            await _publish(acc, _emit_synthetic(acc, "ai.skipped", {
                "code": code, "fingerprint": ctx.get("fingerprint") or code,
                "action": decision.action,
                "confidence": decision.confidence,
                "threshold": min_conf,
                "reason": "置信度低于自动执行阈值，未执行",
            }))
            return
        try:
            if decision.action in ("adb_restart_game", "oas_restart"):
                res = await _ai_repair_action(acc, decision.action,
                                              ctx.get("fingerprint") or code)
            else:
                # 保留 skip/stop_today 等旧执行路径；不再接受语义错误的旧重启动作
                res = await run_action(acc, decision.action,
                                       {"span": f"ai:{acc}:{code}:{int(time.time())}"})
            AI.record_decision(acc=acc, code=code, fingerprint=ctx.get("fingerprint") or code,
                               action=decision.action, confidence=decision.confidence,
                               mode=AI.mode, stage=decision.meta.get("stage", "text"),
                               images=decision.meta.get("images", 0), executed=True,
                               result=json.dumps(res, ensure_ascii=False)[:800] if isinstance(res, dict) else "")
            if decision.action not in ("adb_restart_game", "oas_restart"):
                await _set_handling(acc, ctx.get("fingerprint") or code, "ai_done", 1.0,
                                    source="ai", active=False,
                                    detail=f"AI 执行：{decision.action}")
            ev = _emit_synthetic(acc, "ai.executed",
                                 {"action": decision.action,
                                  "fingerprint": ctx.get("fingerprint") or code,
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


@app.get("/api/runner/health")
async def runner_health():
    """Runner data-plane health, separate from the gateway HTTP health."""
    import time as _time
    from runner.store import RunnerStore
    from runner import settings as _rset

    s = RunnerStore(DB)
    hb = s.service_heartbeat()
    alive = bool(hb and _time.time() - float(hb.get("heartbeat_at") or 0)
                 <= _rset.HEARTBEAT_STALE_S)
    enabled = bool(_rset.RUNNER_ENABLED)
    ctl = s.control()
    ok = alive if enabled else True
    return JSONResponse(status_code=200 if ok else 503, content={
        "status": "ok" if ok else "runner_down",
        "enabled": enabled,
        "runner_alive": alive,
        "process_enabled": bool(ctl.get("process_enabled")),
        "emergency_stop": bool(ctl.get("emergency_stop")),
        "actions_enabled": bool(_rset.ACTIONS_ENABLED),
        "heartbeat_age_s": round(_time.time() - float(hb.get("heartbeat_at") or 0), 1) if hb else None,
    })


@app.get("/api/health")
async def health():
    """机器可读健康检查（agent/doctor 用，不需要 token，不含密钥）。"""
    import shutil as _shutil
    import subprocess as _sub
    import urllib.request as _req
    from datetime import datetime as _dt

    checks: dict[str, dict] = {}

    # 数据库
    try:
        con = sqlite3.connect(DB)
        con.execute("SELECT 1 FROM events LIMIT 1").fetchone()
        con.close()
        checks["db"] = {"ok": True, "path": DB}
    except Exception as e:  # noqa: BLE001
        checks["db"] = {"ok": False, "error": f"{type(e).__name__}: {e}", "path": DB}

    # OAS HTTP
    if OAS_SERVER:
        try:
            with _req.urlopen(OAS_SERVER.rstrip("/") + "/script_menu", timeout=3) as r:
                r.read(2048)
            checks["oas_server"] = {"ok": True, "url": OAS_SERVER}
        except Exception as e:  # noqa: BLE001
            checks["oas_server"] = {"ok": False, "url": OAS_SERVER, "error": str(e)[:200]}
    else:
        checks["oas_server"] = {"ok": None, "error": "OAS_SERVER_URL 未设置"}

    # 容器/托管进程（没有 docker 时 ok=None）
    if SUPERVISOR is not None:
        st = SUPERVISOR.status()
        checks["oas_container"] = {"ok": st.get("ok"), "status": st.get("status"),
                                   "supervised": True, "pid": st.get("pid")}
    else:
        try:
            r = _sub.run(["docker", "inspect", OAS_SVC.load().get("container", "oas"),
                          "--format", "{{.State.Status}}|{{.Config.Image}}"],
                         capture_output=True, text=True, timeout=5)
            if r.returncode == 0:
                status, _, image = r.stdout.strip().partition("|")
                checks["oas_container"] = {"ok": status == "running", "status": status, "image": image}
            else:
                checks["oas_container"] = {"ok": None, "error": (r.stderr or "docker inspect 失败")[-200:]}
        except Exception as e:  # noqa: BLE001
            checks["oas_container"] = {"ok": None, "error": f"{type(e).__name__}: {e}"}

    # 事件目录
    if EVENT_ROOT:
        checks["event_root"] = {"ok": EVENT_ROOT.is_dir(), "path": str(EVENT_ROOT)}
    else:
        checks["event_root"] = {"ok": False, "error": "OAS_EVENT_ROOT 未设置"}


    # 磁盘
    try:
        du = _shutil.disk_usage(str(EVENT_ROOT or "."))
        checks["disk"] = {"ok": du.free > 2 * 1024**3, "free_gb": round(du.free / 1024**3, 1)}
    except Exception as e:  # noqa: BLE001
        checks["disk"] = {"ok": None, "error": str(e)[:200]}

    running = sum(1 for a in ACCOUNTS.values() if a.get("state") in ("RUNNING", "PREPARING"))
    # 部署模式：容器在跑 = docker；容器不在但 OAS HTTP 通 = native；都不通 = offline
    if SUPERVISOR is not None:
        oas_mode = "supervised"
    elif (checks.get("oas_container") or {}).get("ok"):
        oas_mode = "docker"
    elif (checks.get("oas_server") or {}).get("ok"):
        oas_mode = "native"
    else:
        oas_mode = "offline"
    hard_fail = any(c.get("ok") is False for k, c in checks.items()
                    if k in ("db", "event_root"))
    # native 模式下没有容器是正常的，不算 degraded
    some_fail = any(c.get("ok") is False for k, c in checks.items()
                    if not (oas_mode == "native" and k == "oas_container"))
    status = "error" if hard_fail else ("degraded" if some_fail else "ok")
    return {
        "status": status,
        "checked_at": _dt.now().astimezone().isoformat(timespec="seconds"),
        "gateway": {"version": app.version, "proc_mode": "supervised" if SUPERVISOR is not None else "external",
                    "port": 8765, "oas_server": OAS_SERVER or "", "oas_mode": oas_mode},
        "accounts": {"total": len(ACCOUNTS), "running": running,
                     "by_state": {s: sum(1 for a in ACCOUNTS.values() if a.get("state") == s)
                                  for s in ("IDLE", "RUNNING", "PREPARING", "NEEDS_HUMAN")}},
        "checks": checks,
    }


@app.exception_handler(Exception)
async def unhandled_exception(request: Request, exc: Exception):
    """未捕获异常也返回 JSON，前端不会把 "Internal Server Error" 当 JSON 解析。"""
    import traceback
    traceback.print_exc()
    return JSONResponse(status_code=500, content={
        "detail": {"code": "INTERNAL", "message": f"{type(exc).__name__}: {exc}"}})


@app.get("/api/ai")
async def get_ai():
    """AI 托管状态：是否启用、模式、额度、触发条件。

    以前只能靠环境变量开启、界面里没有任何入口 —— 这个接口就是面板的入口数据源。
    """
    cfg = ai_config.load()
    limit = cfg.get("daily_limit") or 1
    accounts = []
    ignored = 0
    for aid, a in ACCOUNTS.items():
        if (a.get("state") or "IDLE") == "IDLE":
            ignored += 1
    used = AI.quota_used()
    if ACCOUNTS:
        accounts.append({"id": "全局", "used": used,
                         "remaining": max(0, limit - used)})
    return {
        **ai_config.public(cfg),
        "trigger": {
            "threshold": ai_ops.SELF_HEAL_THRESHOLD,
            "window_s": int(ai_ops.SELF_HEAL_WINDOW),
            "cooldown_s": int(AI_COOLDOWN),
        },
        "accounts": accounts,
        "ignored_accounts": ignored,
    }


@app.put("/api/ai")
async def put_ai(payload: dict = Body(default={})):
    """保存 AI 托管配置（落盘 0600），并热更新到运行中的编排器。"""
    try:
        cfg = ai_config.save(payload)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    AI.apply(api_key=cfg["api_key"], model=cfg["model"], base_url=cfg["base_url"],
             mode=cfg["mode"], daily_limit=cfg["daily_limit"])
    global _AUTO_LEARN
    _AUTO_LEARN = bool(cfg.get("auto_learn", True))
    return {**ai_config.public(cfg), "saved": True}


@app.get("/api/i18n")
async def get_i18n():
    """兜底翻译状态：官方词典（OAS zh_CN.xml）+ 术语表 + AI 缓存。"""
    return {"cache": I18N.cache_size(),
            "oas_xml": bool(I18N_XML and I18N_XML.is_file())}


@app.post("/api/i18n/fill")
async def fill_i18n(payload: dict = Body(default={})):
    """把仍为英文的界面标签用 AI 翻一遍并缓存（一次性，之后零成本）。

    - 不传 texts 时自动从 OAS 活模型收集（约 0.4s）；
    - 已被官方词典/术语表覆盖的不会再送去翻译；
    - 没配 AI key 时返回 400，已有的确定性兜底不受影响。
    """
    cfg = ai_config.load()
    if not cfg.get("api_key"):
        raise HTTPException(status_code=400, detail="AI 未配置：先在「AI 托管」里填 API Key")

    texts = [str(t) for t in (payload.get("texts") or []) if str(t).strip()]
    if not texts:
        if not OAS_SERVER or not ACCOUNTS:
            raise HTTPException(status_code=400, detail="没有账号或未接 OAS，无法自动收集待翻译文本")
        aid = next(iter(ACCOUNTS))

        def collect():
            ok, menu = fetch_menu(OAS_SERVER)
            if not ok:
                return []
            args = {}
            for task in [t for tasks in menu.values() for t in tasks]:
                ok2, d = fetch_args(OAS_SERVER, aid, task)
                if ok2 and isinstance(d, dict):
                    args[task] = d
            return I18N.candidate_labels(build_form_schema(args, menu, load_i18n(I18N_XML)))

        texts = await asyncio.to_thread(collect)
    # 只翻真正翻不出来的；已是中文/已有译文的别浪费钱
    texts = [t for t in dict.fromkeys(texts)
             if I18N.translate(t) is None and all(ord(c) < 128 for c in t)]
    if not texts:
        return {"requested": 0, "translated": 0, "cache": I18N.cache_size(), "done": True}
    got = await asyncio.to_thread(I18N.ai_translate, texts, cfg)
    return {"requested": len(texts), "translated": len(got),
            "cache": I18N.cache_size(), "done": len(got) >= max(1, len(texts) * 0.8)}


@app.get("/api/env")
async def get_env(refresh: bool = False):
    """本机能力探测：前端据此**隐藏**不可用的按钮，而不是让人点了才失败。"""
    return _mask_oas_env(env_probe.probe(
        _OAS_ROOT, _os.environ.get("OAS_PYTHON") or "python3",
        OAS_SERVER, _os.environ.get("OAS_EVENT_ROOT"), refresh=refresh))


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


@app.post("/api/accounts/{aid}/issue/dismiss")
async def dismiss_issue(aid: str):
    """忽略当前处方卡片（只清当前故障，不动历史/通知）。

    必须后端清：`issue` 是 `rt["last_error"]` 的投影，前端清掉后下次
    快照/刷新又会回来。
    """
    _acc_or_404(aid)
    le = _project(aid).pop("last_error", None)
    if le:
        evt = _emit_synthetic(aid, "issue.dismissed",
                              {"code": le.get("code"), "by": "user"})
        await _publish(aid, evt)
    return {"dismissed": bool(le), "code": (le or {}).get("code")}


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
    """账号投影的薄包装：取全局 rt/seq 后交给纯函数 engine.projection。

    WS snapshot 与 REST 都走这里，保证两处字段完全一致。
    展示逻辑本身在 projection.py（可独立测试，不依赖 FastAPI / 全局状态）。
    """
    return projection.snapshot_account(aid, a, _project(aid), SEQ.get(aid, 0))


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


def _oasgate_template_path() -> _Path:
    env = _os.environ.get("OAS_TEMPLATE_FILE")
    if env:
        return _Path(env)
    return _Path(__file__).resolve().parents[1] / "oas-templates" / "oasgate-template.json"


def _task_key(name: str) -> str:
    """OAS Task 名 -> 配置 JSON 的 snake_case key。"""
    import re as _re
    return _re.sub(r"(?<!^)(?=[A-Z])", "_", str(name)).lower()


def _apply_routine_to_config(data: dict, routine_id: str, routine_tasks: list[str]) -> list[str]:
    """只启用方案内任务，并重置 next_run；其余任务禁用但保留字段。"""
    from datetime import datetime as _dt
    now = _dt.now().strftime("%Y-%m-%d %H:%M:%S")
    wanted = {_task_key(x) for x in routine_tasks}
    changed = []
    for task, val in data.items():
        if not isinstance(val, dict) or not isinstance(val.get("scheduler"), dict):
            continue
        sched = val["scheduler"]
        enabled = task in wanted or task == "restart"
        if sched.get("enable") != enabled:
            changed.append(task)
        sched["enable"] = enabled
        sched["next_run"] = now if enabled else "2023-01-01 00:00:00"
    return changed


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
    serial = str(emu.get("serial") or "127.0.0.1:16384").strip()
    routine_id = str(payload.get("routine") or "daily-basic").strip()
    routine = next((r for r in ROUTINES if r["id"] == routine_id), None)
    if routine is None:
        raise HTTPException(status_code=400, detail={
            "code": "BAD_ROUTINE", "message": f"未知任务方案：{routine_id}", "hint": ""})

    if not _OAS_ROOT:
        raise HTTPException(status_code=409, detail={"code": "NO_OAS_ROOT",
                                                     "message": "未设置 OAS_ROOT"})
    tpl = _oasgate_template_path()
    dst = _Path(_OAS_ROOT) / "config" / f"{aid}.json"
    if dst.exists():
        raise HTTPException(status_code=409, detail={"code": "CONFIG_EXISTS",
                                                     "message": f"配置文件已存在：{dst.name}"})
    if not tpl.is_file():
        raise HTTPException(status_code=500, detail={
            "code": "TEMPLATE_MISSING", "message": f"模板不存在：{tpl}",
            "hint": "从 MAVEL 生成 oas-templates/oasgate-template.json"})
    try:
        data = json.loads(tpl.read_text(encoding="utf-8"))
        data["config_name"] = aid
        data["running_task"] = ""
        script = data.setdefault("script", {})
        script.setdefault("device", {})["serial"] = serial
        script.setdefault("error", {})["notify_config"] = ""
        script["error"]["notify_enable"] = False
        # 模板里已脱敏；这里再做一次防御，避免未来模板回退带出 key。
        if isinstance(data.get("global_game"), dict):
            tf = data["global_game"].get("team_flow")
            if isinstance(tf, dict):
                tf["enable"] = False
                for k in ("username", "password", "broker", "ca"):
                    if k in tf:
                        tf[k] = ""
                # Pydantic 枚举：空串不是合法值，必须回落到默认值
                tf["transport"] = "TCP"
        kk = data.get("kekkai_utilize")
        if isinstance(kk, dict) and isinstance(kk.get("utilize_config"), dict):
            kk["utilize_config"]["select_friend_list"] = "same_server"
        fj = data.get("find_jade")
        if isinstance(fj, dict) and isinstance(fj.get("find_jade_config"), dict):
            fj["find_jade_config"]["sup_account_count"] = 1
        changed = _apply_routine_to_config(data, routine_id, list(routine["tasks"]))
        dst.parent.mkdir(parents=True, exist_ok=True)
        tmp = dst.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(dst)
        created_file = str(dst)
    except HTTPException:
        raise
    except Exception as e:  # noqa: BLE001
        raise HTTPException(status_code=500, detail={
            "code": "WRITE_FAILED", "message": f"写配置文件失败：{e}", "hint": ""})

    ACCOUNTS[aid] = {"id": aid, "name": name, "emu": emu.get("kind") or "—",
                     "state": "IDLE", "serial": serial}
    evt = _emit_synthetic(aid, "state.changed",
                          {"from": None, "to": "IDLE", "by": "user", "reason": "通过向导创建"})
    await _publish(aid, evt)
    return {"id": aid, "name": name, "config_file": created_file,
            "routine": routine_id, "enabled_tasks": changed,
            "started": False}


async def _audit_control(acc: str, action: str, request: Request | None, **extra):
    """把用户/接口发起的控制动作落库，回答「谁在什么时候点了什么」。"""
    client = ""
    ua = ""
    if request is not None:
        client = getattr(request.client, "host", "") or ""
        ua = (request.headers.get("user-agent") or "")[:120]
    ev = _emit_synthetic(acc, "action.requested", {
        "action": action,
        "by": "user",
        "client": client,
        "user_agent": ua,
        **extra,
    })
    await _publish(acc, ev)


@app.post("/api/accounts/{aid}/interaction")
async def set_interaction(aid: str, payload: dict = Body(default={})):
    """暂停/恢复 OASGate 对该配置的自动交互；不停止 OAS 任务。"""
    a = ACCOUNTS.get(aid)
    if not a:
        raise HTTPException(status_code=404, detail={"code": "NOT_FOUND", "message": f"账号 {aid} 不存在"})
    paused = bool(payload.get("paused"))
    FLAGS.set_paused(aid, paused)
    a["interaction_paused"] = paused
    ev = _emit_synthetic(aid, "interaction.changed", {
        "paused": paused, "by": "user",
        "reason": "用户暂停 OASGate 交互" if paused else "用户恢复 OASGate 交互",
    })
    await _publish(aid, ev)
    return {"ok": True, "acc": aid, "interaction_paused": paused}


@app.post("/api/accounts/{aid}/runs", status_code=202)
async def start_run(aid: str, payload: dict = Body(default={}),
                    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
                    request: Request = None):
    a = _acc_or_404(aid)
    # 幂等优先：同一 key 的重复请求必须返回同一回执，哪怕状态已变
    run_id, created = IDEMPOTENCY.get_or_create(idempotency_key)
    if not created:
        return {"accepted": True, "run_id": run_id, "replayed": True}
    if a["state"] in ("RUNNING", "PREPARING"):
        await _audit_control(aid, "start", request, rejected="already_running")
        raise HTTPException(status_code=409, detail={"code": "ALREADY_RUNNING",
                                                     "message": "该账号已在运行", "hint": ""})
    # 投影可能滞后：直接问 OAS 一次，避免“正在跑又被 start”导致 OAS 先停后起失败。
    oas_state = await _oas_state(aid) if OAS_SERVER else None
    if oas_state == "RUNNING":
        await _audit_control(aid, "start", request, rejected="oas_running")
        raise HTTPException(status_code=409, detail={
            "code": "OAS_ALREADY_RUNNING",
            "message": "OAS 报告该账号正在运行，已拒绝重复启动",
            "hint": "等它空闲，或先停止再启动；不要重复点开始"})
    if created:
        await _audit_control(aid, "start", request, oas_state=oas_state)
        if not OAS_SERVER:
            raise HTTPException(status_code=409, detail={
                "code": "OAS_NOT_READY", "message": "OAS server 不可达，无法启动账号",
                "hint": "检查 OAS_SERVER_URL / OAS_SUPERVISED / OAS 日志"})
        ok, msg = await asyncio.to_thread(script_action, OAS_SERVER, aid, "start")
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
        asyncio.create_task(_watch_external_start(aid, timeout=START_READY_TIMEOUT))
    return {"accepted": True, "run_id": run_id, "managed": bool(OAS_SERVER)}


@app.delete("/api/accounts/{aid}/runs/current", status_code=202)
async def stop_run(aid: str, idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
                   request: Request = None):
    a = _acc_or_404(aid)
    if a["state"] in ("IDLE", "NEEDS_HUMAN"):
        raise HTTPException(status_code=409, detail={"code": "NOT_RUNNING",
                                                     "message": "该账号当前没有在运行", "hint": ""})
    _, created = IDEMPOTENCY.get_or_create(idempotency_key)
    if created:
        await _audit_control(aid, "stop", request)
        if not OAS_SERVER:
            raise HTTPException(status_code=409, detail={
                "code": "OAS_NOT_READY", "message": "OAS server 不可达，无法停止账号", "hint": ""})
        ok, msg = await asyncio.to_thread(script_action, OAS_SERVER, aid, "stop")
        if not ok:
            raise HTTPException(status_code=502, detail={"code": "STOP_FAILED",
                                                          "message": msg, "hint": ""})
        evt = _emit_synthetic(aid, "state.changed",
                              {"from": a["state"], "to": "IDLE", "by": "user", "reason": "用户停止"})
        a["state"] = "IDLE"
        await _publish(aid, evt)
    return {"accepted": True, "managed": bool(OAS_SERVER)}


@app.post("/api/accounts/{aid}/actions/{act}", status_code=202)
async def run_action(aid: str, act: str, payload: dict = Body(default={}),
                     request: Request = None):
    a = _acc_or_404(aid)
    if act not in VALID_ACTIONS:
        raise HTTPException(status_code=400, detail={"code": "INVALID_ACTION",
                                                     "message": f"未知动作 {act}", "hint": ""})
    span = payload.get("span") or f"acc:{aid}"
    if str(span).startswith("ai:"):
        await _audit_control(aid, act, request, by="ai", span=str(span)[:80])
    else:
        await _audit_control(aid, act, request, span=str(span)[:80])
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

    if OAS_SERVER:
        # 只做「脚本进程」的启停；重启游戏/模拟器没有对应 OAS API，
        # 不假装执行，避免和 OASX 的按钮抢操作。
        if how == "stop":
            ok, msg = await asyncio.to_thread(script_action, OAS_SERVER, aid, "stop")
            executed = ok
            message = "已停止 OAS 脚本进程" if ok else msg
        elif how == "restart":
            if act in ("retry", "resume", "reconnect"):
                st = await _oas_state(aid)
                if st == "RUNNING":
                    executed = False
                    message = "OAS 已在运行，未重复启动"
                else:
                    ok, msg = await asyncio.to_thread(script_action, OAS_SERVER, aid, "start")
                    executed = ok
                    message = "已重启 OAS 脚本进程" if ok else msg
            else:
                executed = False
                message = f"OAS 不支持「{act}」，请用 OAS 面板或服务页重启"
    else:
        message = "OAS server 不可达，动作未执行"

    # 状态流转仍以事件驱动，且只在动作真正生效时改
    if how == "restart":
        target = "RUNNING"
    elif how == "stop":
        target = "IDLE"
    else:
        target = a["state"]

    if executed and target != a["state"]:
        evt = _emit_synthetic(aid, "state.changed",
                              {"from": a["state"], "to": target, "by": "user",
                               "reason": f"处方动作：{act}"})
        a["state"] = target
        await _publish(aid, evt)

    # 异步补发结果事件：202 只是"受理"，真正的成败要等引擎给证据
    if OAS_SERVER and executed and how == "restart":
        asyncio.create_task(_watch_external_start(aid, timeout=START_READY_TIMEOUT))

    return {"accepted": True, "deduped": False, "executed": executed,
            "managed": bool(OAS_SERVER), "message": message, "pending_result": executed}


async def _watch_external_start(aid: str, timeout: float = 20.0):
    """容器模式：OAS 自己起脚本，网关只等 state.changed/task.started 确认。"""
    started = time.monotonic()
    while time.monotonic() - started < timeout:
        st = (ACCOUNTS.get(aid) or {}).get("state")
        if st == "RUNNING":
            ev = _emit_synthetic(aid, "action.result",
                                 {"action": "start", "ok": True, "reason": "引擎已就绪",
                                  "duration_ms": int((time.monotonic() - started) * 1000)})
            await _publish(aid, ev)
            return
        if st == "NEEDS_HUMAN":
            await _fail_run(aid, "启动后引擎进入需处理状态")
            return
        await asyncio.sleep(0.5)
    await _fail_run(aid, "启动超时：OAS 没有进入运行状态")


async def _fail_run(aid: str, reason: str):
    """启动失败：发 action.result + 回到需处理，避免卡在 PREPARING。"""
    ev = _emit_synthetic(aid, "action.result",
                         {"action": "start", "ok": False, "reason": reason, "duration_ms": 0})
    await _publish(aid, ev)
    await _ensure_needs_human(aid, reason)


@app.get("/api/accounts/{aid}/schema")
async def account_schema(aid: str):
    """配置页的 FormSchema：字段 + 当前值 + 中文标签，全来自 OAS 活模型。

    实测全量 55 个任务的 args 只需 ~0.4s，所以不缓存 —— 缓存只会让人改完看到旧值。
    """
    _acc_or_404(aid)
    if not OAS_SERVER:
        raise HTTPException(status_code=503, detail={
            "code": "OAS_REQUIRED",
            "message": "配置页需要 OAS 在线（未设置 OAS_SERVER_URL）",
            "hint": "见 docs/DEPLOY.md ②：填容器可被宿主机访问的地址",
        })

    def build():
        ok, menu = fetch_menu(OAS_SERVER)
        if not ok:
            return None, str(menu)
        args = {}
        for task in [t for tasks in menu.values() for t in tasks]:
            ok2, d = fetch_args(OAS_SERVER, aid, task)
            if ok2 and isinstance(d, dict):
                args[task] = d
        return build_form_schema(args, menu, load_i18n(I18N_XML)), ""

    sc, err = await asyncio.to_thread(build)
    if sc is None:
        raise HTTPException(status_code=503, detail={
            "code": "OAS_UNREACHABLE",
            "message": f"读不到 OAS 的配置模型：{err}", "hint": "",
        })
    # rev 用配置文件本身：PUT 的乐观锁比的就是它
    path = _account_config_path(aid)
    rev = ""
    if path.exists():
        st = path.stat()
        rev = f"{int(st.st_mtime)}-{int(st.st_size)}"
    return {**sc, "rev": rev, "source": "oas"}


def _find_arg(task_args: dict, group: str, arg: str) -> dict | None:
    for it in task_args.get(group) or []:
        if isinstance(it, dict) and it.get("name") == arg:
            return it
    return None


def _set_path(node: dict, tri: tuple[str, str, str], value) -> None:
    """把 task.group.字段 写进配置 JSON —— key 本身就是文件路径，不需要改名表。"""
    task, group, arg = tri
    cur = node.setdefault(task, {})
    if not isinstance(cur, dict):
        raise ValueError(f"{task} 不是对象")
    cur = cur.setdefault(group, {})
    if not isinstance(cur, dict):
        raise ValueError(f"{task}.{group} 不是对象")
    cur[arg] = value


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


@app.get("/api/oas/errors")
async def oas_global_errors(key: str | None = None, limit: int = 50):
    """OAS 父进程/全局错误流：不关联任何配置。"""
    if key:
        d = await asyncio.to_thread(ERROR_TRACE.get_error, GLOBAL_ACC, key)
        if d is None:
            raise HTTPException(status_code=404, detail={"code": "ERROR_NOT_FOUND"})
        return d
    items = await asyncio.to_thread(ERROR_TRACE.list_errors, GLOBAL_ACC, limit)
    return {"items": items, "total": len(items), "scope": "global"}


@app.get("/api/accounts/{aid}/errors")
async def account_errors(aid: str, key: str | None = None, limit: int = 50):
    """错误处理追溯：错误、自动修复、AI 判定/执行、最终状态。"""
    if key:
        d = await asyncio.to_thread(ERROR_TRACE.get_error, aid, key)
        if d is None:
            raise HTTPException(status_code=404, detail={"code": "ERROR_NOT_FOUND"})
        return d
    items = await asyncio.to_thread(ERROR_TRACE.list_errors, aid, limit)
    return {"items": items, "total": len(items),
            "account_state": (ACCOUNTS.get(aid) or {}).get("state")}


@app.get("/api/tasks/catalog")
async def task_catalog():
    return {"tasks": TASKS.catalog()}


@app.get("/api/accounts/{aid}/tasks")
async def get_account_tasks(aid: str):
    if not _OAS_ROOT:
        raise HTTPException(status_code=409, detail={"code": "NO_OAS_ROOT"})
    try:
        return {"tasks": await asyncio.to_thread(TASKS.list_tasks, _OAS_ROOT, aid)}
    except Exception as e:  # noqa: BLE001
        raise HTTPException(status_code=500, detail={"code": "TASK_READ_FAILED",
                                                     "message": str(e)})


@app.patch("/api/accounts/{aid}/tasks/{task}")
async def patch_account_task(aid: str, task: str, payload: dict = Body(default={})):
    """任务中心只写 scheduler.enable / scheduler.next_run。"""
    if not _OAS_ROOT:
        raise HTTPException(status_code=409, detail={"code": "NO_OAS_ROOT"})
    meta = TASKS.task_meta(task)
    if meta is None:
        raise HTTPException(status_code=400, detail={"code": "TASK_UNSUPPORTED",
                                                     "message": f"任务中心暂不支持 {task}"})
    enabled = payload.get("enabled")
    next_run = payload.get("next_run")
    if enabled is None and next_run is None:
        raise HTTPException(status_code=400, detail={"code": "EMPTY_PAYLOAD"})
    values = {}
    if enabled is not None:
        values[("enable", bool(enabled))] = True
    if next_run is not None:
        try:
            TASKS.validate_next_run(str(next_run))
        except ValueError as e:
            raise HTTPException(status_code=400, detail={"code": "BAD_TIME", "message": str(e)})
        values[("next_run", str(next_run))] = True
    if OAS_SERVER:
        def apply():
            ok, args = fetch_args(OAS_SERVER, aid, task)
            if not ok or not isinstance(args, dict):
                raise RuntimeError(f"读不到 {task} 的配置模型")
            for (arg, val) in values:
                item = _find_arg(args, "scheduler", arg)
                if item is None:
                    raise RuntimeError(f"OAS 配置模型缺少 scheduler.{arg}")
                ok2, msg = set_arg(OAS_SERVER, aid, task, "scheduler", arg, val,
                                    types=item.get("type") or "string")
                if not ok2:
                    raise RuntimeError(msg)
        try:
            await asyncio.to_thread(apply)
        except Exception as e:  # noqa: BLE001
            raise HTTPException(status_code=422, detail={"code": "HOTLOAD_REJECTED",
                                                         "message": str(e)})
    else:
        try:
            await asyncio.to_thread(TASKS.patch_file, _OAS_ROOT, aid, task,
                                    enabled=bool(enabled) if enabled is not None else None,
                                    next_run=str(next_run) if next_run is not None else None)
        except Exception as e:  # noqa: BLE001
            raise HTTPException(status_code=422, detail={"code": "WRITE_FAILED",
                                                         "message": str(e)})
    return {"ok": True, "task": task,
            "tasks": await asyncio.to_thread(TASKS.list_tasks, _OAS_ROOT, aid)}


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

    # key 就是 OAS 的命名空间：task.group.字段，同时也是配置文件里的 JSON 路径
    applied: list[str] = []
    rejected: dict[str, str] = {}
    hotload: dict[str, str] = {}

    if OAS_SERVER:
        task_args: dict[str, dict] = {}
        for k, v in values.items():
            tri = split_key(k)
            if tri is None:
                rejected[k] = "key 必须是 任务.分组.字段"
                continue
            task, group, arg = tri
            if task not in task_args:
                ok, d = fetch_args(OAS_SERVER, aid, task)
                task_args[task] = d if ok and isinstance(d, dict) else {}
            item = _find_arg(task_args[task], group, arg)
            if item is None:
                hotload[k] = "OAS 的配置模型里没有这个字段"
                continue
            # types 用 OAS 自己的类型名，它会据此做值转换
            ok, msg = set_arg(OAS_SERVER, aid, task, group, arg, v,
                              types=item.get("type") or "string")
            hotload[k] = "oas" if ok else msg

        fails = {k: m for k, m in hotload.items() if m != "oas"}
        # OAS 在线但拒绝/不认识这些字段：**绝不**降级写文件，
        # 否则等于往用户配置里写它根本不读的垃圾。
        if fails and not all(m.startswith("连不上 OAS") for m in fails.values()):
            raise HTTPException(status_code=422, detail={
                "code": "HOTLOAD_REJECTED",
                "message": f"OAS 拒绝了 {len(fails)} 个字段，未写入",
                "hint": "字段名与 OAS 的配置模型对不上，写进去也无效",
                "rejected": fails,
            })
        applied = [k for k, m in hotload.items() if m == "oas"]

    # 没走成 OAS 的（离线 / OAS 不可达）：直接写文件。
    # 因为 key 本身就是文件路径，这里不会再写坏结构。
    need_file = [k for k in values if k not in applied and k not in rejected]
    if need_file:
        # 重新读：OAS 可能刚写过盘，用入口时的副本会把它覆盖回去
        merged = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
        wrote = False
        for k in need_file:
            tri = split_key(k)
            if tri is None:
                rejected[k] = "key 必须是 任务.分组.字段"
                continue
            try:
                _set_path(merged, tri, values[k])
            except ValueError as e:
                rejected[k] = str(e)
                continue
            applied.append(k)
            wrote = True
        if wrote:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(merged, ensure_ascii=False, indent=2), encoding="utf-8")

    # 全部被拒绝时不落盘：否则会白白改 rev，让别的写入者误判冲突
    if not applied:
        return {"applied": [], "requires_restart": [], "rev": cur_rev,
                "rejected": rejected, "hotload": hotload, "hotloaded": False}

    new_rev = cur_rev
    if path.exists():
        st = path.stat()
        new_rev = f"{int(st.st_mtime)}-{int(st.st_size)}"

    evt = _emit_synthetic(aid, "config.changed",
                          {"paths": applied, "by": "user", "requires_restart": [],
                           "values": {k: values[k] for k in applied if k in values}})
    await _publish(aid, evt)

    return {"applied": applied, "requires_restart": [], "rev": new_rev,
            "rejected": rejected, "hotload": hotload,
            "hotloaded": any(m == "oas" for m in hotload.values())}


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
    from datetime import timedelta as _td
    # 与 /stats 用同一个窗口：含今天在内的 N 个自然日（不是滚动 N×24 小时）
    since = (day_start() - _td(days=max(0, days - 1))) if days else None
    return list_runs(aid, since=since, result=result, limit=limit)


@app.get("/api/accounts/{aid}/runs/{rid}")
async def get_run_detail(aid: str, rid: str):
    """一次运行的任务详情：耗时、步骤、资源收益、邀请日志、告警。"""
    _acc_or_404(aid)
    d = await asyncio.to_thread(REPORT.run_detail, aid, rid)
    if not d:
        raise HTTPException(status_code=404, detail={"code": "RUN_NOT_FOUND", "id": rid})
    return d


@app.post("/api/accounts/{aid}/ui/learn")
async def learn_ui_template(aid: str, payload: dict = Body(default={})):
    """从未知界面截图学习关闭按钮模板（写 OAS learned 目录，navigator 动态加载）。"""
    _acc_or_404(aid)
    if not _OAS_ROOT:
        raise HTTPException(status_code=409, detail={"code": "NO_OAS_ROOT"})
    if not AI.api_key:
        raise HTTPException(status_code=409, detail={"code": "AI_DISABLED"})
    res = await asyncio.to_thread(
        UI_LEARN.learn, aid, _OAS_ROOT,
        api_key=AI.api_key, model=AI.model, base_url=AI.base_url,
        label_hint=str(payload.get("hint") or ""),
    )
    ev = _emit_synthetic(aid, "ui.learned", {
        "ok": bool(res.get("ok")), "auto": False,
        "template": res.get("template"), "label": res.get("label"),
        "confidence": res.get("confidence"), "error": res.get("error"),
    })
    await _publish(aid, ev)
    return res


@app.get("/api/accounts/{aid}/ui/learned")
async def list_learned_templates(aid: str):
    """已学习的弹窗模板列表（按账号过滤）。"""
    _acc_or_404(aid)
    if not _OAS_ROOT:
        return []
    return [x for x in UI_LEARN.list_learned(_OAS_ROOT) if x.get("acc") == aid]


# ───────────────────────── OAS 服务托管（同源，无令牌） ─────────────────────────

_SVC = OAS_SVC.load()




def _accounts_idle() -> bool:
    """真正空闲才允许更新/重启。

    state=RUNNING 只代表 OAS 脚本进程还活着；「待命/等待下一次调度」也是
    RUNNING，但 current.task 为空。旧逻辑把所有 RUNNING 都当忙，导致
    待命账号永远无法手动更新/自动更新。
    """
    for aid, a in ACCOUNTS.items():
        state = a.get("state") or "IDLE"
        if state in ("PREPARING", "QUEUED"):
            return False
        if state != "RUNNING":
            continue
        rt = _project(aid)
        cur = rt.get("current") or {}
        task = str(cur.get("task") or "").strip()
        if task and task != "—":
            return False
        raw = rt.get("schedule_raw")
        if raw:
            try:
                if any(str(b.get("st")) == "running" for b in projection.project_schedule(raw)):
                    return False
            except Exception:  # noqa: BLE001
                pass
    return True


@app.get("/api/oas/overview")
async def oas_overview():
    """无 token 的只读概览：证明 OAS 管理入口在，且不泄露路径/remote URL。

    写操作（重启/更新/切分支/切版本）仍然需要 X-OAS-Token。
    """
    cfg = OAS_SVC.load()
    repo = await asyncio.to_thread(OAS_SVC.repo_state, cfg)
    if SUPERVISOR is not None:
        container = SUPERVISOR.status()
    else:
        container = await asyncio.to_thread(OAS_SVC.container_state, cfg)
    repo_public = {k: repo.get(k) for k in ("ok", "branch", "head", "subject", "dirty")}
    ps = repo.get("patches") or {}
    repo_public["patches"] = {k: ps.get(k) for k in
                              ("ok", "state", "base", "head", "applied", "total", "error")}
    return {"repo": repo_public, "container": container, "idle": _accounts_idle(),
            "mode": (container or {}).get("status")}


@app.get("/api/oas/auto-update")
async def oas_auto_update_get():
    return {"settings": OAS_AUTO.load_settings(), "last": OAS_AUTO.load_last()}


@app.put("/api/oas/auto-update")
async def oas_auto_update_put(payload: dict = Body(default={})):
    cur = OAS_AUTO.load_settings()
    at = str(payload.get("at") or cur.get("at") or "05:20").strip()
    import re as _re
    if not _re.match(r"^([01]\d|2[0-3]):[0-5]\d$", at):
        raise HTTPException(status_code=400, detail={"code": "BAD_TIME",
                                                     "message": "时间格式应为 HH:MM"})
    cur.update({
        "enabled": bool(payload.get("enabled", cur.get("enabled"))),
        "at": at,
        "remote": str(payload.get("remote") or cur.get("remote") or "upstream").strip(),
        "branch": str(payload.get("branch") or cur.get("branch") or "dev").strip(),
    })
    return {"ok": True, "settings": OAS_AUTO.save_settings(cur)}


@app.post("/api/oas/auto-update/run")
async def oas_auto_update_run(payload: dict = Body(default={})):
    if not _OAS_ROOT:
        raise HTTPException(status_code=409, detail={"code": "NO_OAS_ROOT"})
    if not _accounts_idle() and not bool(payload.get("force")):
        return {"ok": False, "error": "账号正在运行任务，拒绝自动更新"}
    res = await asyncio.to_thread(
        OAS_AUTO.run, root=_OAS_ROOT,
        remote=str(payload.get("remote") or "upstream"),
        branch=str(payload.get("branch") or "dev"),
        restart_fn=(SUPERVISOR.restart if SUPERVISOR is not None else None),
        health_fn=lambda: OAS_SVC.oas_healthy(OAS_SERVER, timeout=90),
    )
    return res


@app.get("/api/oas/status")
async def oas_status():
    cfg = OAS_SVC.load()
    repo = await asyncio.to_thread(OAS_SVC.repo_state, cfg)
    if SUPERVISOR is not None:
        container = SUPERVISOR.status()
    else:
        container = await asyncio.to_thread(OAS_SVC.container_state, cfg)
    return {"repo": repo, "container": container, "idle": _accounts_idle(),
            "settings": {"remote": cfg.get("remote") or "", "branch": cfg.get("branch") or ""},
            "server_url": OAS_SERVER or ""}


@app.get("/api/oas/patches")
async def oas_patches_status():
    cfg = OAS_SVC.load()
    return await asyncio.to_thread(OAS_SVC.patches, cfg)


@app.post("/api/oas/patches/apply")
async def oas_patches_apply(payload: dict = Body(default={})):
    """从 manifest base clean 状态应用补丁；默认重启并健康检查。"""
    cfg = OAS_SVC.load()
    return await asyncio.to_thread(
        OAS_SVC.apply_patches, cfg,
        restart=bool(payload.get("restart", True)), server_url=OAS_SERVER,
        idle=_accounts_idle(), force=bool(payload.get("force")),
        restart_fn=(SUPERVISOR.restart if SUPERVISOR is not None else None))


@app.post("/api/oas/patches/reset")
async def oas_patches_reset(payload: dict = Body(default={})):
    """移除补丁，回到 manifest base；默认重启并健康检查。"""
    cfg = OAS_SVC.load()
    return await asyncio.to_thread(
        OAS_SVC.reset_patches, cfg,
        restart=bool(payload.get("restart", True)), server_url=OAS_SERVER,
        idle=_accounts_idle(), force=bool(payload.get("force")),
        restart_fn=(SUPERVISOR.restart if SUPERVISOR is not None else None))


@app.get("/api/oas/branches")
async def oas_branches():
    return await asyncio.to_thread(OAS_SVC.branches, OAS_SVC.load())


@app.post("/api/oas/fetch")
async def oas_fetch(payload: dict = Body(default={})):
    cfg = OAS_SVC.load()
    return await asyncio.to_thread(OAS_SVC.fetch, cfg, str(payload.get("remote") or cfg.get("remote") or "origin"))


@app.post("/api/oas/checkout")
async def oas_checkout(payload: dict = Body(default={})):
    return await asyncio.to_thread(OAS_SVC.checkout, OAS_SVC.load(), str(payload.get("branch") or ""))


@app.post("/api/oas/remote")
async def oas_remote(payload: dict = Body(default={})):
    return await asyncio.to_thread(OAS_SVC.set_remote_url, OAS_SVC.load(),
                                   str(payload.get("name") or "origin"), str(payload.get("url") or ""))


@app.post("/api/oas/pull")
async def oas_pull(payload: dict = Body(default={})):
    cfg = OAS_SVC.load()
    return await asyncio.to_thread(OAS_SVC.pull_ff, cfg,
                                   str(payload.get("remote") or cfg.get("remote") or "origin"),
                                   str(payload.get("branch") or ""))


@app.post("/api/oas/action")
async def oas_action(payload: dict = Body(default={})):
    action = str(payload.get("action") or "restart")
    if action in ("restart", "stop") and not _accounts_idle() and not bool(payload.get("force")):
        return {"ok": False, "error": "账号正在运行任务，拒绝重启/停止（可勾选强制）"}
    if SUPERVISOR is not None:
        fn = {"start": SUPERVISOR.start, "stop": SUPERVISOR.stop, "restart": SUPERVISOR.restart}.get(action)
        if not fn:
            return {"ok": False, "error": f"未知 action：{action}"}
        ok, msg = await asyncio.to_thread(fn)
        return {"ok": ok, "action": action, "error": "" if ok else msg}
    return await asyncio.to_thread(OAS_SVC.docker_action, OAS_SVC.load(), action)


@app.get("/api/oas/logs")
async def oas_logs(tail: int = 120):
    if SUPERVISOR is not None:
        return {"ok": True, "lines": SUPERVISOR.log_tail(tail)}
    return await asyncio.to_thread(OAS_SVC.logs, OAS_SVC.load(), tail)


@app.get("/api/oas/versions")
async def oas_versions(remote: str = "", branch: str = "", fetch: bool = False,
                       limit: int = 20):
    """版本总览：当前 HEAD / 远端最新 / 领先落后 / tags / 最近提交 / 切换历史。"""
    cfg = OAS_SVC.load()
    return await asyncio.to_thread(
        OAS_SVC.versions, cfg, remote or cfg.get("remote") or "upstream",
        branch or cfg.get("branch") or "",
        fetch_first=bool(fetch), limit=max(1, min(int(limit or 20), 50)))


@app.post("/api/oas/version")
async def oas_version(payload: dict = Body(default={})):
    """切换到指定 tag/commit/分支；默认重启并做健康检查，失败回滚。"""
    ref = str(payload.get("ref") or "").strip()
    if not ref:
        raise HTTPException(status_code=400, detail={"code": "BAD_REF",
                                                     "message": "缺少 ref（tag/commit/分支）", "hint": ""})
    return await asyncio.to_thread(
        OAS_SVC.checkout_version, OAS_SVC.load(), ref,
        restart=bool(payload.get("restart", True)), server_url=OAS_SERVER,
        idle=_accounts_idle(), force=bool(payload.get("force")),
        restart_fn=(SUPERVISOR.restart if SUPERVISOR is not None else None),
        use_patches=bool(payload.get("patches")))


@app.post("/api/oas/update")
async def oas_update(payload: dict = Body(default={})):
    cfg = OAS_SVC.load()
    return await asyncio.to_thread(
        OAS_SVC.update, cfg,
        str(payload.get("remote") or cfg.get("remote") or "origin"),
        str(payload.get("branch") or ""),
        restart=bool(payload.get("restart", True)),
        server_url=OAS_SERVER, idle=_accounts_idle(), force=bool(payload.get("force")),
        restart_fn=(SUPERVISOR.restart if SUPERVISOR is not None else None),
        use_patches=bool(payload.get("patches")),
    )


@app.get("/api/accounts/{aid}/stats")
async def get_stats(aid: str, days: int = 7):
    """近 N 天按任务的成功率与平均耗时。"""
    _acc_or_404(aid)
    return daily_stats(aid, days=days)


@app.get("/api/report/daily")
async def get_daily_report(date: str | None = None, aid: str | None = None, format: str = "json"):
    """按自然日汇总任务次数 / 失败 / 资源收益，默认昨天。

    - format=text：直接返回可发 Server 酱的 markdown，宿主 cron 不用再解析 JSON
    - aid：只报一个账号；不传则报所有已发现账号
    - 数据全部来自 events 表（task.finished + RES_SNAPSHOT 日志），口径与历史页一致
    """
    from datetime import date as _date
    if aid:
        _acc_or_404(aid)
    day = None
    if date:
        try:
            day = _date.fromisoformat(date)
        except ValueError:
            raise HTTPException(status_code=400, detail="date 需要 YYYY-MM-DD")
    rep = REPORT.build_report(day, [aid] if aid else list(ACCOUNTS))
    if format == "text":
        return PlainTextResponse(rep["text"])
    return rep


@app.get("/api/report/daily/v2")
async def get_daily_report_v2(date: str | None = None, format: str = "json"):
    """日报 v2：账号资源变化 + 任务明细，缺失字段显示 —。

    - format=text：纯文本 Markdown/文本
    - 定时任务每天 00:05 生成前一天的 /data/reports/YYYY-MM-DD.{json,md}
    """
    from datetime import date as _date, datetime, timedelta
    day = None
    if date:
        try:
            day = _date.fromisoformat(date)
        except ValueError:
            raise HTTPException(status_code=400, detail="date 需要 YYYY-MM-DD")
    else:
        day = (datetime.now(REPORT_V2._tz()).date() - timedelta(days=1))
    rep = await asyncio.to_thread(REPORT_V2.build, day, list(ACCOUNTS))
    if format == "text":
        return PlainTextResponse(REPORT_V2.render(rep))
    return rep


@app.post("/api/report/daily/v2/push")
async def push_daily_report_v2(payload: dict = Body(default={})):
    """手动生成并推送指定日期的日报（默认昨天）。"""
    from datetime import date as _date, datetime, timedelta
    raw = str(payload.get("date") or "").strip()
    try:
        day = _date.fromisoformat(raw) if raw else (datetime.now(REPORT_V2._tz()).date() - timedelta(days=1))
    except ValueError:
        raise HTTPException(status_code=400, detail="date 需要 YYYY-MM-DD")
    return await asyncio.to_thread(REPORT_V2.push_day, day, list(ACCOUNTS))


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
