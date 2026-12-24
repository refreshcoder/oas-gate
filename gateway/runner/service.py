"""Runner data-plane process.

Phase 2 supports observe and a single human-approved step in assist mode.
It never starts/stops the game, never logs in and never restarts anything.
All accounts default to DISABLED; action execution is additionally gated by
RUNNER_ACTIONS_ENABLED and per-action approval.
"""
from __future__ import annotations

import asyncio
import os
import random
import signal
import time
from datetime import datetime
from pathlib import Path

from . import settings
from . import retention as RETENTION
from .actions import ActionRegistry
from .device import AdbDevice, DeviceActor, DeviceError, discover_accounts
from .perception import PageClassifier, PageResult
from .playbook import PlaybookRegistry
from .store import RunnerStore


def _expect_ok(expect: dict, page: str) -> bool:
    if not expect:
        return False
    any_pages = expect.get("any_page") or []
    if page in any_pages:
        return True
    return page == str(expect.get("page") or "")


def _is_expired(expires_at: str) -> bool:
    if not expires_at:
        return False


def _elapsed_since(iso: str) -> float:
    try:
        return max(0.0, time.time() - datetime.fromisoformat(iso).timestamp())
    except Exception:  # noqa: BLE001
        return 0.0
    try:
        return datetime.fromisoformat(expires_at).timestamp() <= time.time()
    except Exception:  # noqa: BLE001
        return False


class RunnerService:
    def __init__(self, store: RunnerStore, *, oas_root: str | None = None,
                 asset_root: str | None = None,
                 devices: dict[str, DeviceActor] | None = None,
                 classifier: PageClassifier | None = None,
                 allow_actions: bool | None = None,
                 registry: ActionRegistry | None = None,
                 playbook_registry: PlaybookRegistry | None = None,
                 observe_min_s: float | None = None,
                 observe_max_s: float | None = None,
                 action_delay_min_s: float | None = None,
                 action_delay_max_s: float | None = None,
                 verify_min_s: float | None = None,
                 verify_max_s: float | None = None,
                 verify_retry_max: int | None = None,
                 approval_ttl_s: int | None = None):
        self.store = store
        self.oas_root = Path(oas_root or settings.OAS_ROOT)
        self.asset_root = Path(asset_root or settings.ASSET_ROOT)
        self.allow_actions = settings.ACTIONS_ENABLED if allow_actions is None else bool(allow_actions)
        self.serials = discover_accounts(self.oas_root)
        for acc in self.serials:
            store.ensure_account(acc)
        if devices is not None:
            self.devices = devices
        else:
            # One actor per serial: even a misconfigured duplicate account
            # must never get a second concurrent ADB command channel.
            by_serial: dict[str, DeviceActor] = {}
            self.devices = {}
            for acc, serial in self.serials.items():
                actor = by_serial.get(serial)
                if actor is None:
                    actor = DeviceActor(AdbDevice(
                        serial, timeout=settings.SCREENSHOT_TIMEOUT_S,
                        allow_actions=self.allow_actions))
                    by_serial[serial] = actor
                self.devices[acc] = actor
        self.classifier = classifier or PageClassifier(self.asset_root)
        self.registry = registry or ActionRegistry(self.asset_root)
        self.playbooks = playbook_registry or PlaybookRegistry(self.asset_root)
        self.observe_min_s = float(
            settings.OBSERVE_MIN_S if observe_min_s is None else observe_min_s)
        self.observe_max_s = float(
            settings.OBSERVE_MAX_S if observe_max_s is None else observe_max_s)
        self.action_delay_min_s = float(
            settings.ACTION_DELAY_MIN_S if action_delay_min_s is None else action_delay_min_s)
        self.action_delay_max_s = float(
            settings.ACTION_DELAY_MAX_S if action_delay_max_s is None else action_delay_max_s)
        self.verify_min_s = float(settings.VERIFY_MIN_S if verify_min_s is None else verify_min_s)
        self.verify_max_s = float(settings.VERIFY_MAX_S if verify_max_s is None else verify_max_s)
        self.verify_retry_max = max(0, min(1, int(
            settings.VERIFY_RETRY_MAX if verify_retry_max is None else verify_retry_max)))
        self.approval_ttl_s = int(
            settings.APPROVAL_TTL_S if approval_ttl_s is None else approval_ttl_s)
        self._stop = asyncio.Event()
        self._last_pages: dict[str, str] = {}
        self._shot_counter = 0

    def stop(self) -> None:
        self._stop.set()

    # ---------- capture ----------
    def _shot_root(self) -> Path:
        return Path(os.environ.get("RUNNER_SHOT_ROOT") or "/tmp/oas-runner-shots")

    def _save_shot(self, acc: str, frame, name: str = "latest") -> str:
        try:
            p = self._shot_root() / acc / f"{name}.png"
            frame.save_png(p)
            return str(p)
        except Exception:  # noqa: BLE001
            return ""

    async def _capture(self, acc: str, *, kind: str = "latest") -> tuple[object, PageResult, str]:
        actor = self.devices.get(acc)
        if actor is None:
            raise DeviceError(f"no device configured for {acc}")
        frame = await actor.screenshot()
        result = self.classifier.classify(frame)
        shot = self._save_shot(acc, frame, kind)
        self.store.touch_usage(acc)
        return frame, result, shot

    def _record_observation(self, acc: str, result: PageResult, shot: str) -> None:
        before = self._last_pages.get(acc)
        self._last_pages[acc] = result.page
        self.store.update_account(
            acc, runner_state="OBSERVING", last_page=result.page,
            last_error=result.unknown_reason or "",
            last_seen_at=time.strftime("%Y-%m-%dT%H:%M:%S%z"),
            last_screenshot=shot)
        if result.page != before:
            self.store.add_event(acc, "runner.page.changed", {
                "page": result.page,
                "confidence": result.confidence,
                "unknown_reason": result.unknown_reason,
                "matches": [
                    {"id": m.id, "score": round(m.score, 4), "roi": m.roi,
                     "rect": m.rect}
                    for m in result.matches
                ],
            })
        if result.page == "page_unknown" and before != "page_unknown":
            self.store.add_event(acc, "runner.page.unknown", {
                "reason": result.unknown_reason or "unknown page",
            })

    async def observe_once(self, acc: str) -> dict:
        """Capture/classify one frame; never performs an input action."""
        frame, result, shot = await self._capture(acc)
        self._record_observation(acc, result, shot)
        return {
            "acc": acc, "page": result.page,
            "confidence": result.confidence,
            "blocking": result.blocking,
            "unknown_reason": result.unknown_reason,
            "screenshot": shot,
        }

    # ---------- Phase 2 manual action ----------
    def _finish_step(self, approval_id: str, result: str, **fields) -> None:
        try:
            self.store.finish_run_step(approval_id, result, **fields)
        except Exception:  # noqa: BLE001
            # Trace bookkeeping must never break safety handling.
            pass

    async def _handle_request(self, acc: str) -> None:
        req = self.store.pending_request(acc)
        if not req:
            return
        if not self.store.claim_request(req["id"], acc):
            return
        if not self.allow_actions:
            self.store.finish_request(req["id"], "rejected:actions_disabled")
            self.store.add_event(acc, "runner.action.rejected", {
                "request_id": req["id"], "action_id": req["action_id"],
                "reason": "actions disabled"})
            return
        action_id = str(req["action_id"])
        if self.registry.get(action_id) is None:
            self.store.finish_request(req["id"], "rejected:unknown_action")
            self.store.add_event(acc, "runner.action.rejected", {
                "request_id": req["id"], "action_id": action_id,
                "reason": "unknown action"})
            self.store.update_account(acc, runner_state="IDLE",
                                      last_error=f"unknown action: {action_id}")
            return
        try:
            frame, result, shot = await self._capture(acc, kind="before")
        except Exception as e:  # noqa: BLE001
            self.store.finish_request(req["id"], "failed:capture")
            self.store.pause_safety(acc, f"proposal capture failed: {e}")
            self.store.add_event(acc, "runner.safety_paused", {
                "reason": f"proposal capture failed: {e}", "phase": "proposal"})
            return
        self._record_observation(acc, result, shot)
        # A pause/disable/emergency/mode change may race the capture. Never
        # create an approval from stale state; cancel the claimed request.
        a = self.store.account(acc) or {}
        ctl = self.store.control()
        if (not a.get("enabled") or a.get("runner_state") in
                ("PAUSED_SAFETY", "PAUSED_MANUAL", "DISABLED")
                or a.get("mode") != "assist"
                or ctl.get("emergency_stop") or not ctl.get("process_enabled")):
            self.store.finish_request(req["id"], "cancelled:state_changed")
            self.store.add_event(acc, "runner.action.cancelled", {
                "request_id": req["id"], "action_id": action_id,
                "reason": "account/control state changed during proposal"})
            return
        if result.blocking or result.page == "page_unknown":
            reason = ("blocking page: " + result.page if result.blocking
                      else "unknown page during action proposal")
            self.store.finish_request(req["id"], f"rejected:{reason}")
            self.store.pause_safety(acc, reason)
            self.store.add_event(acc, "runner.action.rejected", {
                "request_id": req["id"], "action_id": action_id,
                "page": result.page, "reason": reason})
            self.store.add_event(acc, "runner.safety_paused", {
                "reason": reason, "page": result.page, "phase": "perception"})
            return
        resolved = self.registry.resolve(action_id, frame, result.page)
        if resolved is None:
            self.store.finish_request(req["id"], "rejected:page_or_target")
            self.store.add_event(acc, "runner.action.rejected", {
                "request_id": req["id"], "action_id": action_id,
                "page": result.page,
                "reason": "action not available on current page or target not found",
            })
            self.store.update_account(acc, runner_state="IDLE",
                                      last_error="action not available on current page")
            return
        allowed, limit_reason = self.store.action_allowed(acc, action_id)
        if not allowed:
            self.store.finish_request(req["id"], f"rejected:{limit_reason}")
            self.store.pause_safety(acc, limit_reason)
            self.store.add_event(acc, "runner.action.rejected", {
                "request_id": req["id"], "action_id": action_id,
                "reason": limit_reason,
            })
            self.store.add_event(acc, "runner.safety_paused", {
                "reason": limit_reason, "phase": "quota"})
            return
        proposal = {
            "action_id": action_id,
            "page": result.page,
            "confidence": result.confidence,
            "point": resolved["point"],
            "rect": resolved["rect"],
            "score": resolved["score"],
            "risk": resolved["risk"],
            "expect": resolved["expect"],
            "kind": resolved["kind"],
            "swipe": resolved.get("swipe"),
            "screenshot_before": shot,
        }
        run_id = str(a.get("run_id") or "")
        run = self.store.run(run_id) if run_id else None
        if not run or run.get("status") != "running":
            run_id = self.store.start_run(
                acc, str(a.get("mode") or "assist"),
                str(a.get("playbook_id") or action_id))
            self.store.update_account(acc, run_id=run_id)
        approval_id = self.store.create_approval(
            acc, run_id=run_id, step_id=action_id,
            proposal=proposal, page=result.page,
            confidence=result.confidence, risk=resolved["risk"],
            ttl_s=self.approval_ttl_s)
        self.store.add_run_step(
            run_id, acc, action_id, page_before=result.page,
            approval_id=approval_id, screenshot_before=shot)
        self.store.update_account(
            acc, runner_state="WAITING_APPROVAL", run_id=run_id,
            step_index=0, playbook_id=action_id, last_error="waiting approval")
        self.store.finish_request(req["id"], "processed")
        self.store.add_event(acc, "runner.action.proposed", {
            "approval_id": approval_id, "request_id": req["id"], **proposal,
        })

    async def _finish_playbook(self, acc: str, playbook_id: str,
                               run_id: str) -> None:
        self.store.update_playbook_state(
            acc, status="done", approval_id="", last_error="",
        )
        self.store.end_current_run(acc, "completed", f"playbook {playbook_id}")
        self.store.update_account(acc, runner_state="IDLE", playbook_id="",
                                  last_error="")
        self.store.add_event(acc, "runner.playbook.completed", {
            "playbook_id": playbook_id, "run_id": run_id})

    async def _process_playbook(self, acc: str, account: dict) -> dict | None:
        state = self.store.active_playbook(acc)
        if not state:
            return None
        pb = self.playbooks.get(str(state.get("playbook_id") or ""))
        if pb is None:
            reason = f"unknown playbook: {state.get('playbook_id')}"
            self.store.pause_safety(acc, reason)
            self.store.add_event(acc, "runner.playbook.paused", {
                "reason": reason, "playbook_id": state.get("playbook_id")})
            return {"kind": "playbook_paused", "reason": reason}
        if _elapsed_since(str(state.get("started_at") or "")) > pb.max_duration_s:
            reason = f"playbook duration limit {pb.max_duration_s}s"
            self.store.pause_safety(acc, reason)
            self.store.add_event(acc, "runner.playbook.paused", {
                "reason": reason, "playbook_id": pb.id})
            return {"kind": "playbook_paused", "reason": reason}
        approval_id = str(state.get("approval_id") or "")
        if approval_id:
            ap = self.store.approval(approval_id)
            if not ap:
                reason = "playbook approval disappeared"
                self.store.pause_safety(acc, reason)
                return {"kind": "playbook_paused", "reason": reason}
            st = str(ap.get("status") or "")
            if st in ("pending", "approved", "executing"):
                return {"kind": "playbook_waiting", "approval_id": approval_id}
            if st == "executed":
                next_idx = int(state.get("step_index") or 0) + 1
                if next_idx >= len(pb.steps) or next_idx >= pb.max_steps:
                    await self._finish_playbook(acc, pb.id, str(state.get("run_id") or ""))
                    return {"kind": "playbook_done", "playbook_id": pb.id}
                self.store.update_playbook_state(
                    acc, step_index=next_idx, approval_id="", status="running",
                    last_error="")
                self.store.update_account(acc, runner_state="IDLE", last_error="")
                self.store.add_event(acc, "runner.playbook.step.done", {
                    "playbook_id": pb.id, "step_index": next_idx - 1,
                    "approval_id": approval_id})
                return {"kind": "playbook_step_done", "step_index": next_idx}
            reason = f"playbook step approval {st}: {ap.get('reason') or ''}"
            self.store.pause_safety(acc, reason)
            self.store.add_event(acc, "runner.playbook.paused", {
                "reason": reason, "playbook_id": pb.id,
                "approval_id": approval_id})
            return {"kind": "playbook_paused", "reason": reason}
        step_idx = int(state.get("step_index") or 0)
        if step_idx >= len(pb.steps) or step_idx >= pb.max_steps:
            await self._finish_playbook(acc, pb.id, str(state.get("run_id") or ""))
            return {"kind": "playbook_done", "playbook_id": pb.id}
        step = pb.steps[step_idx]
        action_id = step.action_id
        if self.registry.get(action_id) is None:
            reason = f"unknown playbook action: {action_id}"
            self.store.pause_safety(acc, reason)
            self.store.add_event(acc, "runner.playbook.paused", {
                "reason": reason, "playbook_id": pb.id})
            return {"kind": "playbook_paused", "reason": reason}
        try:
            frame, result, shot = await self._capture(acc, kind="before")
        except Exception as e:  # noqa: BLE001
            reason = f"playbook capture failed: {e}"
            self.store.pause_safety(acc, reason)
            self.store.add_event(acc, "runner.playbook.paused", {
                "reason": reason, "playbook_id": pb.id})
            return {"kind": "playbook_paused", "reason": reason}
        self._record_observation(acc, result, shot)
        if result.blocking or result.page == "page_unknown":
            reason = ("blocking page: " + result.page if result.blocking
                      else "unknown page in playbook")
            self.store.pause_safety(acc, reason)
            self.store.add_event(acc, "runner.playbook.paused", {
                "reason": reason, "playbook_id": pb.id, "step_index": step_idx})
            return {"kind": "playbook_paused", "reason": reason}
        resolved = self.registry.resolve(action_id, frame, result.page)
        if resolved is None:
            reason = f"playbook action unavailable on {result.page}: {action_id}"
            self.store.pause_safety(acc, reason)
            self.store.add_event(acc, "runner.playbook.paused", {
                "reason": reason, "playbook_id": pb.id, "step_index": step_idx})
            return {"kind": "playbook_paused", "reason": reason}
        expect = dict(resolved.get("expect") or {})
        if step.expect_page:
            expect["page"] = step.expect_page
        resolved["expect"] = expect
        allowed, limit_reason = self.store.action_allowed(acc, action_id)
        if not allowed:
            self.store.pause_safety(acc, limit_reason)
            self.store.add_event(acc, "runner.playbook.paused", {
                "reason": limit_reason, "playbook_id": pb.id})
            return {"kind": "playbook_paused", "reason": limit_reason}
        run_id = str(state.get("run_id") or account.get("run_id") or "")
        run = self.store.run(run_id) if run_id else None
        if not run or run.get("status") != "running":
            run_id = self.store.start_run(
                acc, str(account.get("mode") or "assist"), pb.id)
            self.store.update_playbook_state(acc, run_id=run_id)
        proposal = {
            "action_id": action_id, "page": result.page,
            "confidence": result.confidence, "point": resolved["point"],
            "rect": resolved["rect"], "score": resolved["score"],
            "risk": resolved["risk"], "expect": expect,
            "kind": resolved["kind"], "swipe": resolved.get("swipe"),
            "screenshot_before": shot, "playbook_id": pb.id,
            "playbook_step_index": step_idx,
        }
        approval_id = self.store.create_approval(
            acc, run_id=run_id, step_id=f"{pb.id}[{step_idx}]",
            proposal=proposal, page=result.page,
            confidence=result.confidence, risk=resolved["risk"],
            ttl_s=self.approval_ttl_s)
        self.store.add_run_step(
            run_id, acc, action_id, page_before=result.page,
            approval_id=approval_id, screenshot_before=shot)
        self.store.update_playbook_state(
            acc, step_index=step_idx, approval_id=approval_id,
            status="waiting_approval", run_id=run_id, last_error="waiting approval")
        self.store.update_account(
            acc, runner_state="WAITING_APPROVAL", run_id=run_id,
            playbook_id=pb.id, last_error="waiting approval")
        self.store.add_event(acc, "runner.playbook.step.proposed", {
            "playbook_id": pb.id, "step_index": step_idx,
            "approval_id": approval_id, "action_id": action_id, **proposal,
        })
        return {"kind": "playbook_proposed", "approval_id": approval_id}

    async def _execute_approval(self, acc: str, approval: dict) -> None:
        aid = approval["id"]
        prop = approval.get("proposal") or {}
        action_id = str(prop.get("action_id") or "")
        run_id = str(approval.get("run_id") or f"run-{aid}")
        if not self.allow_actions:
            self.store.set_approval(aid, "failed", "actions disabled")
            self._finish_step(aid, "failed", error="actions disabled")
            self.store.pause_safety(acc, "actions disabled at execution")
            return
        ctl = self.store.control()
        if ctl.get("emergency_stop") or not ctl.get("process_enabled"):
            self.store.set_approval(aid, "failed", "control stopped")
            self._finish_step(aid, "failed", error="control stopped before execution")
            self.store.pause_safety(acc, "control stopped before execution")
            self.store.add_event(acc, "runner.safety_paused", {
                "reason": "control stopped before execution", "approval_id": aid})
            return
        start = time.monotonic()
        try:
            frame, result, before_shot = await self._capture(acc, kind="before")
        except Exception as e:  # noqa: BLE001
            self.store.set_approval(aid, "failed", f"capture failed: {e}")
            self._finish_step(aid, "failed", error=f"execution capture failed: {e}")
            self.store.pause_safety(acc, f"execution capture failed: {e}")
            return
        self._record_observation(acc, result, before_shot)
        # Page must still be the approved page and target must resolve now.
        resolved = None
        if result.page == str(prop.get("page") or ""):
            resolved = self.registry.resolve(action_id, frame, result.page)
        if resolved is None:
            self.store.set_approval(aid, "failed", "page or target changed")
            self._finish_step(
                aid, "blocked", page_before=result.page, page_after=result.page,
                duration_ms=int((time.monotonic() - start) * 1000),
                screenshot_before=before_shot, screenshot_after=before_shot,
                error="page or target changed before execution")
            self.store.add_action(
                acc, run_id=run_id, step_id=action_id, kind=str(prop.get("kind") or "tap"),
                target=str(prop.get("swipe") or prop.get("point") or ""),
                risk=str(prop.get("risk") or "low"),
                approval_id=aid, source="human", page_before=result.page,
                page_after=result.page, result="blocked",
                duration_ms=int((time.monotonic() - start) * 1000),
                error="page or target changed before execution",
                screenshot_before=before_shot, screenshot_after=before_shot)
            self.store.pause_safety(acc, "page or target changed before execution")
            self.store.add_event(acc, "runner.safety_paused", {
                "reason": "page or target changed before execution", "approval_id": aid})
            return
        point = resolved.get("point") or prop.get("point")
        kind = str(resolved.get("kind") or prop.get("kind") or "tap")
        swipe = resolved.get("swipe") or prop.get("swipe")
        target_label = (f"swipe:{swipe['x1']},{swipe['y1']}->{swipe['x2']},{swipe['y2']}"
                        if kind == "swipe" and swipe else str(point or ""))
        allowed, limit_reason = self.store.consume_action(acc, action_id)
        if not allowed:
            self.store.set_approval(aid, "failed", limit_reason)
            self._finish_step(
                aid, "blocked", page_before=result.page, page_after=result.page,
                duration_ms=int((time.monotonic() - start) * 1000),
                screenshot_before=before_shot, screenshot_after=before_shot,
                error=limit_reason)
            self.store.add_action(
                acc, run_id=run_id, step_id=action_id, kind=kind,
                target=target_label, risk=str(prop.get("risk") or "low"),
                approval_id=aid, source="human", page_before=result.page,
                page_after=result.page, result="blocked",
                duration_ms=int((time.monotonic() - start) * 1000),
                error=limit_reason,
                screenshot_before=before_shot, screenshot_after=before_shot)
            self.store.pause_safety(acc, limit_reason)
            self.store.add_event(acc, "runner.safety_paused", {
                "reason": limit_reason, "approval_id": aid, "phase": "quota"})
            return
        # Random human-like pre-action delay, bounded and auditable.
        if self.action_delay_max_s > 0:
            await asyncio.sleep(random.uniform(self.action_delay_min_s, self.action_delay_max_s))
        ctl = self.store.control()
        if ctl.get("emergency_stop") or not ctl.get("process_enabled"):
            self.store.set_approval(aid, "failed", "stopped before tap")
            self._finish_step(
                aid, "blocked", page_before=result.page, page_after=result.page,
                duration_ms=int((time.monotonic() - start) * 1000),
                screenshot_before=before_shot, screenshot_after=before_shot,
                error="stopped before tap")
            self.store.pause_safety(acc, "stopped before tap")
            return
        actor = self.devices[acc]
        try:
            if kind == "back":
                await actor.back()
            elif kind == "swipe":
                if not swipe:
                    raise DeviceError("swipe proposal missing coordinates")
                await actor.swipe(int(swipe["x1"]), int(swipe["y1"]),
                                  int(swipe["x2"]), int(swipe["y2"]),
                                  int(swipe.get("duration_ms") or 300))
            else:
                await actor.tap(int(point[0]), int(point[1]))
        except Exception as e:  # noqa: BLE001
            self.store.set_approval(aid, "failed", f"device action failed: {e}")
            self._finish_step(
                aid, "failed", page_before=result.page, page_after=result.page,
                duration_ms=int((time.monotonic() - start) * 1000),
                screenshot_before=before_shot, screenshot_after="",
                error=f"device action failed: {e}")
            self.store.add_action(
                acc, run_id=run_id, step_id=action_id, kind=kind,
                target=target_label, risk=str(prop.get("risk") or "low"),
                approval_id=aid, source="human", page_before=result.page,
                page_after=result.page, result="failed",
                duration_ms=int((time.monotonic() - start) * 1000),
                error=f"device action failed: {e}",
                screenshot_before=before_shot, screenshot_after="")
            self.store.pause_safety(acc, f"device action failed: {e}")
            self.store.add_event(acc, "runner.action.failed", {
                "approval_id": aid, "action_id": action_id, "error": str(e)})
            return
        self.store.add_event(acc, "runner.action.executed", {
            "approval_id": aid, "action_id": action_id, "point": point,
            "swipe": swipe, "kind": kind, "page_before": result.page})
        # Verify expected page within timeout. A configured retry extends the
        # verification window once; it never repeats the tap/device input.
        expect = prop.get("expect") or {}
        timeout_s = float(expect.get("timeout_s") or 10)
        verified = False
        after_page = result.page
        after_shot = ""
        retries = 0
        blocking_seen = False
        while not verified:
            deadline = time.monotonic() + timeout_s
            while time.monotonic() < deadline:
                await asyncio.sleep(random.uniform(self.verify_min_s, self.verify_max_s))
                try:
                    _, vres, vshot = await self._capture(acc, kind="after")
                except Exception:  # noqa: BLE001
                    continue
                after_page, after_shot = vres.page, vshot
                self._record_observation(acc, vres, vshot)
                if vres.blocking:
                    blocking_seen = True
                    break
                if _expect_ok(expect, vres.page):
                    verified = True
                    break
            if verified:
                break
            if blocking_seen or after_page == "page_unknown":
                break
            if retries >= self.verify_retry_max:
                break
            ctl = self.store.control()
            if ctl.get("emergency_stop") or not ctl.get("process_enabled"):
                break
            retries += 1
            self.store.add_event(acc, "runner.action.verify_retry", {
                "approval_id": aid, "action_id": action_id,
                "page": after_page, "retry": retries})
        duration_ms = int((time.monotonic() - start) * 1000)
        if verified:
            self.store.set_approval(aid, "executed", "page verified")
            self._finish_step(
                aid, "ok", page_before=result.page, page_after=after_page,
                duration_ms=duration_ms, screenshot_before=before_shot,
                screenshot_after=after_shot, error="")
            self.store.add_action(
                acc, run_id=run_id, step_id=action_id, kind=kind,
                target=target_label, risk=str(prop.get("risk") or "low"),
                approval_id=aid, source="human", page_before=result.page,
                page_after=after_page, result="ok", duration_ms=duration_ms,
                screenshot_before=before_shot, screenshot_after=after_shot)
            self.store.update_account(
                acc, runner_state="IDLE", last_page=after_page,
                last_error="", last_screenshot=after_shot)
            self.store.add_event(acc, "runner.action.verified", {
                "approval_id": aid, "action_id": action_id,
                "page_before": result.page, "page_after": after_page,
                "duration_ms": duration_ms})
            return
        self.store.set_approval(aid, "failed", "expected page not reached")
        self._finish_step(
            aid, "failed", page_before=result.page, page_after=after_page,
            duration_ms=duration_ms, screenshot_before=before_shot,
            screenshot_after=after_shot, error="expected page not reached")
        self.store.add_action(
            acc, run_id=run_id, step_id=action_id, kind=kind,
            target=target_label, risk=str(prop.get("risk") or "low"),
            approval_id=aid, source="human", page_before=result.page,
            page_after=after_page, result="failed", duration_ms=duration_ms,
            error="expected page not reached",
            screenshot_before=before_shot, screenshot_after=after_shot)
        self.store.pause_safety(acc, "expected page not reached")
        self.store.add_event(acc, "runner.action.failed", {
            "approval_id": aid, "action_id": action_id,
            "page_before": result.page, "page_after": after_page,
            "reason": "expected page not reached"})
        self.store.add_event(acc, "runner.safety_paused", {
            "reason": "expected page not reached", "approval_id": aid})

    async def _handle_approval(self, acc: str) -> bool:
        a = self.store.pending_approval(acc)
        if not a:
            return False
        aid = a["id"]
        status = a.get("status") or "pending"
        if status in ("pending", "approved"):
            if self.store.expire_if_due(aid, "approval TTL expired"):
                self._finish_step(aid, "expired", error="approval TTL expired")
                self.store.add_event(acc, "runner.safety_paused", {
                    "reason": "approval TTL expired", "approval_id": aid})
                return True
            # Re-read after the atomic expiry check: human decision or
            # another state transition may have won the race.
            a = self.store.approval(aid) or a
            status = a.get("status") or status
        if status == "pending":
            return True
        if status == "approved":
            if not self.store.claim_approval(aid):
                return True
            a["status"] = "executing"
            await self._execute_approval(acc, a)
            return True
        if status == "executing":
            return True
        # rejected/expired/failed: no device operation; return to IDLE.
        if status == "rejected":
            self._finish_step(aid, "rejected", error=a.get("reason") or "rejected")
            self.store.update_account(acc, runner_state="IDLE", last_error="approval rejected")
            self.store.add_event(acc, "runner.action.rejected", {
                "approval_id": aid, "reason": a.get("reason") or "rejected"})
        elif status == "expired":
            self._finish_step(aid, "expired", error=a.get("reason") or "approval expired")
            self.store.update_account(acc, runner_state="IDLE", last_error="approval expired")
            self.store.add_event(acc, "runner.safety_paused", {
                "approval_id": aid, "reason": "approval expired"})
        else:
            self.store.update_account(acc, runner_state="PAUSED_SAFETY",
                                      last_error=f"approval {status}")
        return True

    async def process_once(self, acc: str) -> dict:
        """Process one control/approval/observation step for an account.

        Exposed for deterministic tests; production uses _account_loop.
        """
        a = self.store.account(acc) or {}
        if a.get("runner_state") == "PAUSED_SAFETY":
            return {"kind": "paused_safety"}
        conflict = self._serial_conflict(acc)
        if conflict:
            reason = f"serial conflict: {acc} 与 {conflict} 共用同一设备"
            self.store.pause_safety(acc, reason)
            self.store.pause_safety(conflict, reason)
            self.store.add_event(acc, "runner.safety_paused", {
                "reason": reason, "other": conflict, "phase": "serial_conflict"})
            self.store.add_event(conflict, "runner.safety_paused", {
                "reason": reason, "other": acc, "phase": "serial_conflict"})
            return {"kind": "serial_conflict", "other": conflict}
        # Approval first: once proposed, no new capture/action may be made
        # until the human decision is handled.
        if await self._handle_approval(acc):
            return {"kind": "approval"}
        pb_out = await self._process_playbook(acc, a)
        if pb_out is not None:
            return pb_out
        req = self.store.pending_request(acc)
        if req:
            if a.get("mode") != "assist":
                self.store.finish_request(req["id"], "rejected:not_assist")
                self.store.add_event(acc, "runner.action.rejected", {
                    "request_id": req["id"], "action_id": req["action_id"],
                    "reason": "mode is not assist"})
                return {"kind": "request_rejected"}
            await self._handle_request(acc)
            return {"kind": "request"}
        res = await self.observe_once(acc)
        if res.get("blocking") or (res.get("page") == "page_unknown"
                                   and a.get("mode") == "assist"):
            reason = ("blocking page: " + str(res.get("page"))
                      if res.get("blocking")
                      else "unknown page in assist mode")
            self.store.pause_safety(acc, reason)
            self.store.add_event(acc, "runner.safety_paused", {
                "reason": reason, "page": res.get("page"), "phase": "perception"})
            return {"kind": "safety_paused", **res,
                    "reason": reason}
        return {"kind": "observed", **res}

    def _serial_conflict(self, acc: str) -> str | None:
        serial = self.serials.get(acc)
        if not serial:
            device = getattr(self.devices.get(acc), "device", None)
            serial = getattr(device, "serial", None)
        if not serial:
            return None
        for other in self.store.accounts():
            if other["acc"] == acc or not other.get("enabled"):
                continue
            if other.get("runner_state") in ("PAUSED_SAFETY", "PAUSED_MANUAL", "DISABLED"):
                continue
            oserial = self.serials.get(other["acc"])
            if not oserial:
                odevice = getattr(self.devices.get(other["acc"]), "device", None)
                oserial = getattr(odevice, "serial", None)
            if oserial == serial:
                return other["acc"]
        return None

    async def _account_loop(self, acc: str) -> None:
        while not self._stop.is_set():
            ctl = self.store.control()
            a = self.store.account(acc) or {}
            if not ctl.get("process_enabled") or ctl.get("emergency_stop"):
                await asyncio.sleep(1.0)
                continue
            if not a.get("enabled"):
                await asyncio.sleep(1.0)
                continue
            if a.get("runner_state") in ("PAUSED_MANUAL", "PAUSED_SAFETY"):
                await asyncio.sleep(1.0)
                continue
            if a.get("mode") not in ("observe", "assist"):
                self.store.pause_safety(acc, f"unsupported mode: {a.get('mode')}")
                self.store.add_event(acc, "runner.safety_paused", {
                    "reason": f"unsupported mode: {a.get('mode')}"})
                await asyncio.sleep(1.0)
                continue
            if a.get("mode") == "assist" and not self.allow_actions:
                self.store.pause_safety(acc, "assist mode requires RUNNER_ACTIONS_ENABLED=1")
                self.store.add_event(acc, "runner.safety_paused", {
                    "reason": "assist mode requires actions enabled"})
                await asyncio.sleep(1.0)
                continue
            try:
                out = await self.process_once(acc)
            except asyncio.CancelledError:
                raise
            except Exception as e:  # noqa: BLE001
                reason = f"{type(e).__name__}: {e}"
                self.store.pause_safety(acc, reason[:500])
                self.store.add_event(acc, "runner.safety_paused", {
                    "reason": reason[:500], "phase": "loop"})
                await asyncio.sleep(1.0)
                continue
            if out.get("kind") in ("approval", "request", "request_rejected",
                                    "paused_safety", "serial_conflict",
                                    "safety_paused", "playbook_waiting",
                                    "playbook_proposed", "playbook_step_done",
                                    "playbook_done", "playbook_paused"):
                await asyncio.sleep(0.25)
            else:
                await asyncio.sleep(random.uniform(self.observe_min_s, self.observe_max_s))

    async def run(self) -> None:
        recovered = self.store.recover_interrupted()
        if recovered.get("executing_approvals") or recovered.get("processing_requests"):
            self.store.add_event("__service__", "runner.service.recovered", recovered)
        self.store.heartbeat(os.getpid())
        self.store.add_event("__service__", "runner.service.started", {
            "pid": os.getpid(), "accounts": sorted(self.serials),
            "actions_enabled": self.allow_actions,
        })
        tasks = [asyncio.create_task(self._account_loop(acc))
                 for acc in self.serials]
        retention_task = asyncio.create_task(RETENTION.retention_loop(
            self.store, self._shot_root()))
        try:
            while not self._stop.is_set():
                self.store.heartbeat(os.getpid())
                await asyncio.sleep(2.0)
        finally:
            self._stop.set()
            for t in tasks:
                t.cancel()
            retention_task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            await asyncio.gather(retention_task, return_exceptions=True)


async def _main() -> None:
    from engine.store import DB

    store = RunnerStore(DB)
    service = RunnerService(store)
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        try:
            loop.add_signal_handler(sig, service.stop)
        except NotImplementedError:
            pass
    await service.run()


if __name__ == "__main__":
    asyncio.run(_main())
