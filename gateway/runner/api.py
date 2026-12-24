"""Runner control API (Phase 0/1: observe-only).

Actions are deliberately not exposed. The API can enable an account and
switch it to observe mode, but cannot send taps/restarts/login commands.
"""
from __future__ import annotations

import time
import os
import hmac
import asyncio
from pathlib import Path

from fastapi import APIRouter, Body, Depends, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse

from . import settings
from .actions import ActionRegistry
from .device import discover_accounts
from .playbook import PlaybookRegistry
from .store import RunnerStore


def _check_token(request: Request) -> None:
    expected = (os.environ.get("OAS_RUNNER_TOKEN")
                or os.environ.get("OAS_API_TOKEN") or "")
    if not expected:
        return
    supplied = request.headers.get("X-API-Token") or ""
    if not supplied:
        auth = request.headers.get("Authorization") or ""
        if auth.lower().startswith("bearer "):
            supplied = auth[7:].strip()
    if not supplied and request.method in ("GET", "HEAD"):
        supplied = request.query_params.get("token") or ""
    if not supplied or not hmac.compare_digest(supplied, expected):
        raise HTTPException(status_code=401, detail={
            "code": "UNAUTHORIZED", "message": "需要 Runner Token"})


router = APIRouter(
    prefix="/api/runner", tags=["runner"],
    dependencies=[Depends(_check_token)],
)


def _store() -> RunnerStore:
    from engine.store import DB

    return RunnerStore(DB)


def _serials() -> dict[str, str]:
    return discover_accounts(settings.OAS_ROOT)


def _registry() -> ActionRegistry:
    return ActionRegistry(settings.ASSET_ROOT)


def _playbook_registry() -> PlaybookRegistry:
    return PlaybookRegistry(settings.ASSET_ROOT)


def _serial_conflict(aid: str, s: RunnerStore) -> str | None:
    serial = _serials().get(aid)
    if not serial:
        return None
    for other in s.accounts():
        if other["acc"] == aid or not other.get("enabled"):
            continue
        if _serials().get(other["acc"]) == serial:
            return other["acc"]
    return None


def _reject_serial_conflict(aid: str, s: RunnerStore) -> None:
    other = _serial_conflict(aid, s)
    if other:
        raise HTTPException(status_code=409, detail={
            "code": "SERIAL_CONFLICT",
            "message": f"账号 {aid} 与 {other} 配置了同一设备 serial；请先禁用另一个账号",
        })


def _require(aid: str) -> dict:
    s = _store()
    known = _serials()
    if aid not in known and s.account(aid) is None:
        raise HTTPException(status_code=404, detail={"code": "NOT_FOUND", "message": f"账号 {aid} 不存在"})
    return s.ensure_account(aid)


def _status(s: RunnerStore) -> dict:
    ctl = s.control()
    hb = s.service_heartbeat()
    now = time.time()
    alive = bool(hb and now - float(hb.get("heartbeat_at") or 0) <= settings.HEARTBEAT_STALE_S)
    return {
        "enabled": settings.RUNNER_ENABLED,
        "actions_enabled": settings.ACTIONS_ENABLED,
        "process_enabled": bool(ctl.get("process_enabled")),
        "emergency_stop": bool(ctl.get("emergency_stop")),
        "stop_reason": ctl.get("stop_reason") or "",
        "service_alive": alive,
        "service_pid": hb.get("pid"),
        "heartbeat_age_s": round(now - float(hb.get("heartbeat_at") or 0), 1) if hb else None,
        "limits": {
            "max_actions_per_min": settings.MAX_ACTIONS_PER_MIN,
            "min_action_interval_s": settings.MIN_ACTION_INTERVAL_S,
            "same_target_cooldown_s": settings.SAME_TARGET_COOLDOWN_S,
            "session_max_minutes": settings.SESSION_MAX_MINUTES,
            "daily_active_max_minutes": settings.DAILY_ACTIVE_MAX_MINUTES,
            "daily_actions_max": settings.DAILY_ACTIONS_MAX,
            "session_actions_max": settings.SESSION_ACTIONS_MAX,
        },
        "accounts": s.accounts(),
    }


@router.get("/status")
async def status():
    return _status(_store())


@router.get("/stream")
async def runner_stream(request: Request, interval: float = 2.0):
    """Lightweight SSE heartbeat; UI refreshes from DB and keeps polling as
    fallback. Event payloads are intentionally only a timestamp."""
    delay = max(0.5, min(10.0, float(interval)))

    async def gen():
        while True:
            if await request.is_disconnected():
                break
            yield f"data: {time.time():.3f}\n\n"
            await asyncio.sleep(delay)

    return StreamingResponse(gen(), media_type="text/event-stream", headers={
        "Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@router.post("/process")
async def set_process(payload: dict = Body(default={})):
    enabled = bool(payload.get("enabled"))
    s = _store()
    s.set_control(process_enabled=1 if enabled else 0)
    s.add_event("__service__", "runner.control.changed", {
        "field": "process_enabled", "value": enabled}, origin="api")
    return _status(s)


@router.post("/emergency-stop")
async def emergency_stop(payload: dict = Body(default={})):
    reason = str(payload.get("reason") or "manual emergency stop")
    s = _store()
    s.emergency_stop(reason)
    s.add_event("__service__", "runner.control.changed", {
        "field": "emergency_stop", "value": True, "reason": reason}, origin="api")
    return _status(s)


@router.post("/emergency-resume")
async def emergency_resume(payload: dict = Body(default={})):
    s = _store()
    s.emergency_resume()
    for a in s.accounts():
        if (a.get("enabled") and a.get("runner_state") not in
                ("PAUSED_SAFETY", "PAUSED_MANUAL", "DISABLED", "WAITING_APPROVAL")):
            s.start_run(a["acc"], str(a.get("mode") or "observe"),
                        str(a.get("playbook_id") or ""))
    s.add_event("__service__", "runner.control.changed", {
        "field": "emergency_stop", "value": False,
        "reason": str(payload.get("reason") or "manual resume")}, origin="api")
    return _status(s)


@router.get("/accounts")
async def accounts():
    return {"accounts": _store().accounts()}


@router.get("/accounts/{aid}")
async def account(aid: str):
    a = _require(aid)
    s = _store()
    return {
        "account": a,
        "usage": s.usage(aid),
        "playbook": s.playbook_state(aid),
        "approvals": s.approvals(aid, 20),
        "events": s.events(aid, 50),
        "actions": s.actions(aid, 50),
    }


@router.post("/accounts/{aid}/enable")
async def enable(aid: str):
    _require(aid)
    s = _store()
    _reject_serial_conflict(aid, s)
    s.stop_playbook(aid, "restarted", "account enabled")
    s.cancel_pending(aid, "account enabled")
    s.start_session(aid)
    cur = s.account(aid) or {}
    mode = str(cur.get("mode") or "observe")
    s.start_run(aid, mode, "observe" if mode == "observe" else "")
    a = s.update_account(aid, enabled=1, runner_state="IDLE", last_error="")
    s.add_event(aid, "runner.control.changed", {"field": "enabled", "value": True}, origin="api")
    return a


@router.post("/accounts/{aid}/disable")
async def disable(aid: str):
    _require(aid)
    s = _store()
    s.stop_playbook(aid, "disabled", "account disabled")
    s.cancel_pending(aid, "account disabled")
    s.end_session(aid)
    s.end_current_run(aid, "disabled", "account disabled")
    a = s.update_account(aid, enabled=0, runner_state="DISABLED", last_error="")
    s.add_event(aid, "runner.control.changed", {"field": "enabled", "value": False}, origin="api")
    return a


@router.post("/accounts/{aid}/mode")
async def mode(aid: str, payload: dict = Body(default={})):
    _require(aid)
    m = str(payload.get("mode") or "observe")
    if m not in ("observe", "assist"):
        raise HTTPException(status_code=400, detail={"code": "UNSUPPORTED_MODE",
                            "message": "只支持 observe/assist"})
    if m == "assist" and not settings.ACTIONS_ENABLED:
        raise HTTPException(status_code=409, detail={"code": "ACTIONS_DISABLED",
                            "message": "assist 需要先启用 RUNNER_ACTIONS_ENABLED=1"})
    s = _store()
    cur = s.account(aid) or {}
    if s.active_playbook(aid):
        raise HTTPException(status_code=409, detail={"code": "PLAYBOOK_ACTIVE",
                            "message": "Playbook 运行中，不能切换模式"})
    if cur.get("enabled"):
        _reject_serial_conflict(aid, s)
    if s.pending_approval(aid):
        raise HTTPException(status_code=409, detail={"code": "APPROVAL_PENDING",
                            "message": "有等待审批的动作，不能切换模式"})
    a = s.update_account(aid, mode=m)
    s.add_event(aid, "runner.control.changed", {"field": "mode", "value": m}, origin="api")
    return a


@router.post("/accounts/{aid}/start")
async def start(aid: str, payload: dict = Body(default={})):
    _require(aid)
    m = str(payload.get("mode") or "observe")
    if m not in ("observe", "assist"):
        raise HTTPException(status_code=400, detail={"code": "UNSUPPORTED_MODE",
                            "message": "只支持 observe/assist"})
    if m == "assist" and not settings.ACTIONS_ENABLED:
        raise HTTPException(status_code=409, detail={"code": "ACTIONS_DISABLED",
                            "message": "assist 需要先启用 RUNNER_ACTIONS_ENABLED=1"})
    s = _store()
    _reject_serial_conflict(aid, s)
    try:
        a = s.start_account(aid, m)
    except ValueError as e:
        raise HTTPException(status_code=409, detail={"code": "SAFETY_PAUSED", "message": str(e)})
    ctl = s.control()
    s.add_event(aid, "runner.control.changed", {
        "field": "start", "mode": m, "process_enabled": bool(ctl.get("process_enabled")),
    }, origin="api")
    return {"account": a, "process_enabled": bool(ctl.get("process_enabled"))}


@router.post("/accounts/{aid}/pause")
async def pause(aid: str, payload: dict = Body(default={})):
    _require(aid)
    s = _store()
    a = s.pause(aid, str(payload.get("reason") or "manual pause"))
    s.add_event(aid, "runner.control.changed", {"field": "pause", "value": True}, origin="api")
    return a


@router.post("/accounts/{aid}/resume")
async def resume(aid: str):
    _require(aid)
    s = _store()
    _reject_serial_conflict(aid, s)
    try:
        a = s.resume(aid)
    except ValueError as e:
        raise HTTPException(status_code=409, detail={"code": "SAFETY_PAUSED", "message": str(e)})
    s.add_event(aid, "runner.control.changed", {"field": "resume", "value": True}, origin="api")
    return a


@router.post("/accounts/{aid}/safety-resume")
async def safety_resume(aid: str, payload: dict = Body(default={})):
    _require(aid)
    s = _store()
    _reject_serial_conflict(aid, s)
    try:
        a = s.safety_resume(aid, str(payload.get("reason") or ""))
    except ValueError as e:
        raise HTTPException(status_code=409, detail={"code": "INVALID_STATE", "message": str(e)})
    s.add_event(aid, "runner.control.changed", {
        "field": "safety_resume", "value": True,
        "reason": str(payload.get("reason") or "")}, origin="api")
    return a


@router.get("/accounts/{aid}/events")
async def events(aid: str, limit: int = 100):
    _require(aid)
    return {"events": _store().events(aid, limit)}


@router.get("/accounts/{aid}/actions")
async def actions(aid: str, limit: int = 100):
    _require(aid)
    return {"actions": _store().actions(aid, limit)}


def _trace_data(s: RunnerStore, run: dict) -> dict:
    started = str(run.get("started_at") or "")
    ended = str(run.get("ended_at") or "")
    evs = list(reversed(s.events(str(run["acc"]), 1000)))
    evs = [e for e in evs if str(e.get("ts") or "") >= started
           and (not ended or str(e.get("ts") or "") <= ended)]
    return {
        "run": run,
        "steps": s.run_steps(str(run["id"])),
        "actions": s.run_actions(str(run["id"])),
        "approvals": s.run_approvals(str(run["id"])),
        "events": evs,
    }


@router.get("/runs")
async def runs(acc: str | None = None, limit: int = 100):
    return {"runs": _store().runs(acc, limit)}


@router.get("/runs/{run_id}")
async def run_detail(run_id: str):
    s = _store()
    run = s.run(run_id)
    if not run:
        raise HTTPException(status_code=404, detail={"code": "RUN_NOT_FOUND"})
    return _trace_data(s, run)


@router.get("/runs/{run_id}/trace")
async def run_trace(run_id: str):
    s = _store()
    run = s.run(run_id)
    if not run:
        raise HTTPException(status_code=404, detail={"code": "RUN_NOT_FOUND"})
    return JSONResponse(
        content=_trace_data(s, run),
        headers={"Content-Disposition": f'attachment; filename="{run_id}.trace.json"'},
    )


@router.get("/accounts/{aid}/runs")
async def account_runs(aid: str, limit: int = 50):
    _require(aid)
    return {"runs": _store().runs(aid, limit)}


@router.get("/accounts/{aid}/trace")
async def account_trace(aid: str, run_id: str | None = None):
    _require(aid)
    s = _store()
    run = s.run(run_id) if run_id else (s.runs(aid, 1) or [None])[0]
    if not run or run.get("acc") != aid:
        raise HTTPException(status_code=404, detail={"code": "RUN_NOT_FOUND"})
    return _trace_data(s, run)


@router.get("/runs/{run_id}/steps/{step_pk}/screenshot")
async def run_step_screenshot(run_id: str, step_pk: int, which: str = "before"):
    s = _store()
    run = s.run(run_id)
    if not run:
        raise HTTPException(status_code=404, detail={"code": "RUN_NOT_FOUND"})
    step = next((x for x in s.run_steps(run_id) if int(x["id"]) == int(step_pk)), None)
    if not step:
        raise HTTPException(status_code=404, detail={"code": "STEP_NOT_FOUND"})
    raw = str(step.get("screenshot_before" if which == "before" else "screenshot_after") or "")
    if not raw:
        raise HTTPException(status_code=404, detail={"code": "NO_SCREENSHOT"})
    root = _shot_root()
    try:
        p = Path(raw).resolve()
        p.relative_to(root)
    except Exception:
        raise HTTPException(status_code=403, detail={"code": "BAD_SCREENSHOT_PATH"})
    if not p.is_file():
        raise HTTPException(status_code=404, detail={"code": "NO_SCREENSHOT"})
    return FileResponse(p, media_type="image/png", headers={"Cache-Control": "no-store"})


@router.get("/actions")
async def action_catalog():
    reg = _registry()
    return {"actions": reg.list(), "load_error": reg.load_error,
            "actions_enabled": settings.ACTIONS_ENABLED}


@router.post("/accounts/{aid}/actions/request")
async def request_action(aid: str, payload: dict = Body(default={})):
    _require(aid)
    if not settings.ACTIONS_ENABLED:
        raise HTTPException(status_code=409, detail={"code": "ACTIONS_DISABLED",
                            "message": "动作执行未启用"})
    action_id = str(payload.get("action_id") or "")
    if _registry().get(action_id) is None:
        raise HTTPException(status_code=404, detail={"code": "UNKNOWN_ACTION"})
    s = _store()
    a = s.account(aid) or {}
    if s.active_playbook(aid):
        raise HTTPException(status_code=409, detail={"code": "PLAYBOOK_ACTIVE",
                            "message": "Playbook 运行中，不能另外提议单步动作"})
    if a.get("mode") != "assist":
        raise HTTPException(status_code=409, detail={"code": "NOT_ASSIST",
                            "message": "当前账号不是 assist 模式"})
    if s.pending_approval(aid) or s.pending_request(aid):
        raise HTTPException(status_code=409, detail={"code": "BUSY",
                            "message": "已有待处理请求或审批"})
    rid = s.request_action(aid, action_id)
    s.add_event(aid, "runner.action.requested", {
        "request_id": rid, "action_id": action_id}, origin="api")
    return {"request_id": rid, "status": "requested"}


@router.get("/playbooks")
async def playbooks():
    reg = _playbook_registry()
    return {"playbooks": reg.list(), "load_error": reg.load_error,
            "actions_enabled": settings.ACTIONS_ENABLED}


@router.get("/accounts/{aid}/playbook")
async def account_playbook(aid: str):
    _require(aid)
    s = _store()
    return {"state": s.playbook_state(aid)}


@router.post("/accounts/{aid}/playbook/start")
async def start_playbook(aid: str, payload: dict = Body(default={})):
    _require(aid)
    if not settings.ACTIONS_ENABLED:
        raise HTTPException(status_code=409, detail={"code": "ACTIONS_DISABLED",
                            "message": "Playbook 需要先启用 RUNNER_ACTIONS_ENABLED=1"})
    s = _store()
    _reject_serial_conflict(aid, s)
    a = s.account(aid) or {}
    if not a.get("enabled") or a.get("mode") != "assist":
        raise HTTPException(status_code=409, detail={"code": "NOT_READY",
                            "message": "账号必须先启用并处于 assist 模式"})
    if s.pending_approval(aid) or s.pending_request(aid) or s.active_playbook(aid):
        raise HTTPException(status_code=409, detail={"code": "BUSY",
                            "message": "已有待处理请求、审批或 Playbook"})
    pid = str(payload.get("playbook_id") or "")
    pb = _playbook_registry().get(pid)
    if pb is None:
        raise HTTPException(status_code=404, detail={"code": "PLAYBOOK_NOT_FOUND"})
    actions = _registry()
    missing = [st.action_id for st in pb.steps if actions.get(st.action_id) is None]
    if missing:
        raise HTTPException(status_code=409, detail={
            "code": "UNKNOWN_ACTION", "message": f"动作未 allowlist: {missing}"})
    run_id = str(a.get("run_id") or "")
    run = s.run(run_id) if run_id else None
    if not run or run.get("status") != "running":
        run_id = s.start_run(aid, "assist", pid)
    state = s.start_playbook(aid, pid, run_id)
    s.add_event(aid, "runner.playbook.started", {
        "playbook_id": pid, "run_id": run_id, "steps": len(pb.steps)}, origin="api")
    return {"state": state}


@router.post("/accounts/{aid}/playbook/stop")
async def stop_playbook(aid: str, payload: dict = Body(default={})):
    _require(aid)
    s = _store()
    s.pause(aid, str(payload.get("reason") or "playbook stopped"))
    s.add_event(aid, "runner.playbook.stopped", {
        "reason": str(payload.get("reason") or "playbook stopped")}, origin="api")
    return {"account": s.account(aid), "state": s.playbook_state(aid)}


@router.get("/accounts/{aid}/approvals")
async def approvals(aid: str, limit: int = 50):
    _require(aid)
    return {"approvals": _store().approvals(aid, limit)}


@router.post("/accounts/{aid}/approvals/{approval_id}")
async def decide_approval(aid: str, approval_id: str,
                          payload: dict = Body(default={})):
    _require(aid)
    s = _store()
    decision = str(payload.get("decision") or "")
    if decision not in ("approve", "reject"):
        raise HTTPException(status_code=400, detail={"code": "BAD_DECISION"})
    ok, ap, code = s.decide_approval_atomic(
        approval_id, aid, decision, str(payload.get("reason") or ""))
    if not ok:
        raise HTTPException(status_code=404 if code == "NOT_FOUND" else 409, detail={
            "code": code,
            "message": {
                "NOT_FOUND": "审批不存在",
                "NOT_PENDING": "审批已不在 pending 状态",
                "EXPIRED": "审批已过期并安全暂停",
            }.get(code, code),
        })
    s.add_event(aid, "runner.action.decision", {
        "approval_id": approval_id, "decision": decision,
        "reason": str(payload.get("reason") or "")}, origin="api")
    return {"approval": ap}


def _shot_root() -> Path:
    return Path(os.environ.get("RUNNER_SHOT_ROOT") or "/tmp/oas-runner-shots").resolve()


@router.get("/accounts/{aid}/screenshot")
async def screenshot(aid: str):
    """Latest observe frame only; never triggers a new capture."""
    a = _require(aid)
    raw = str(a.get("last_screenshot") or "")
    if not raw:
        raise HTTPException(status_code=404, detail={"code": "NO_SCREENSHOT"})
    root = _shot_root()
    try:
        p = Path(raw).resolve()
        p.relative_to(root)
    except Exception:
        raise HTTPException(status_code=403, detail={"code": "BAD_SCREENSHOT_PATH"})
    if not p.is_file():
        raise HTTPException(status_code=404, detail={"code": "NO_SCREENSHOT"})
    return FileResponse(p, media_type="image/png", headers={"Cache-Control": "no-store"})
