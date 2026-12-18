"""Runner control API (Phase 0/1: observe-only).

Actions are deliberately not exposed. The API can enable an account and
switch it to observe mode, but cannot send taps/restarts/login commands.
"""
from __future__ import annotations

import time
import os
from pathlib import Path

from fastapi import APIRouter, Body, HTTPException
from fastapi.responses import FileResponse

from . import settings
from .device import discover_accounts
from .store import RunnerStore

router = APIRouter(prefix="/api/runner", tags=["runner"])


def _store() -> RunnerStore:
    from engine.store import DB

    return RunnerStore(DB)


def _serials() -> dict[str, str]:
    return discover_accounts(settings.OAS_ROOT)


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
        "accounts": s.accounts(),
    }


@router.get("/status")
async def status():
    return _status(_store())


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
    return {"account": a, "events": s.events(aid, 50), "actions": s.actions(aid, 50)}


@router.post("/accounts/{aid}/enable")
async def enable(aid: str):
    _require(aid)
    s = _store()
    a = s.update_account(aid, enabled=1, runner_state="IDLE", last_error="")
    s.add_event(aid, "runner.control.changed", {"field": "enabled", "value": True}, origin="api")
    return a


@router.post("/accounts/{aid}/disable")
async def disable(aid: str):
    _require(aid)
    s = _store()
    a = s.update_account(aid, enabled=0, runner_state="DISABLED", last_error="")
    s.add_event(aid, "runner.control.changed", {"field": "enabled", "value": False}, origin="api")
    return a


@router.post("/accounts/{aid}/mode")
async def mode(aid: str, payload: dict = Body(default={})):
    _require(aid)
    m = str(payload.get("mode") or "observe")
    if m != "observe":
        raise HTTPException(status_code=400, detail={"code": "UNSUPPORTED_MODE",
                            "message": "Phase 1 仅支持 observe 模式"})
    s = _store()
    a = s.update_account(aid, mode=m)
    s.add_event(aid, "runner.control.changed", {"field": "mode", "value": m}, origin="api")
    return a


@router.post("/accounts/{aid}/start")
async def start(aid: str, payload: dict = Body(default={})):
    _require(aid)
    m = str(payload.get("mode") or "observe")
    if m != "observe":
        raise HTTPException(status_code=400, detail={"code": "UNSUPPORTED_MODE",
                            "message": "Phase 1 仅支持 observe 模式"})
    s = _store()
    try:
        a = s.start_observe(aid)
    except ValueError as e:
        raise HTTPException(status_code=409, detail={"code": "SAFETY_PAUSED", "message": str(e)})
    ctl = s.control()
    s.add_event(aid, "runner.control.changed", {
        "field": "start", "mode": "observe", "process_enabled": bool(ctl.get("process_enabled")),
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
