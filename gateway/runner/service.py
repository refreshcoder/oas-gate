"""Runner data-plane process.

Phase 0/1 runs observe-only workers. It never calls tap/swipe/back and never
starts/stops the game. All workers default to DISABLED; enabling is explicit
through the control API/SQLite state.
"""
from __future__ import annotations

import asyncio
import os
import random
import signal
import time
from pathlib import Path

from . import settings
from .device import AdbDevice, DeviceActor, DeviceError, discover_accounts
from .perception import PageClassifier
from .store import RunnerStore


class RunnerService:
    def __init__(self, store: RunnerStore, *, oas_root: str | None = None,
                 asset_root: str | None = None,
                 devices: dict[str, DeviceActor] | None = None,
                 classifier: PageClassifier | None = None,
                 observe_min_s: float | None = None,
                 observe_max_s: float | None = None):
        self.store = store
        self.oas_root = Path(oas_root or settings.OAS_ROOT)
        self.asset_root = Path(asset_root or settings.ASSET_ROOT)
        self.serials = discover_accounts(self.oas_root)
        for acc in self.serials:
            store.ensure_account(acc)
        self.devices = devices or {
            acc: DeviceActor(AdbDevice(serial, timeout=settings.SCREENSHOT_TIMEOUT_S))
            for acc, serial in self.serials.items()
        }
        self.classifier = classifier or PageClassifier(self.asset_root)
        self.observe_min_s = float(
            settings.OBSERVE_MIN_S if observe_min_s is None else observe_min_s)
        self.observe_max_s = float(
            settings.OBSERVE_MAX_S if observe_max_s is None else observe_max_s)
        self._stop = asyncio.Event()
        self._last_pages: dict[str, str] = {}

    def stop(self) -> None:
        self._stop.set()

    async def observe_once(self, acc: str) -> dict:
        """Capture and classify exactly one frame for an account.

        This method is safe to call in tests and never performs an input action.
        """
        actor = self.devices.get(acc)
        if actor is None:
            raise DeviceError(f"no device configured for {acc}")
        frame = await actor.screenshot()
        result = self.classifier.classify(frame)
        shot_dir = Path(os.environ.get("RUNNER_SHOT_ROOT") or "/tmp/oas-runner-shots")
        shot = shot_dir / acc / "latest.png"
        try:
            frame.save_png(shot)
            shot_path = str(shot)
        except Exception:  # noqa: BLE001
            shot_path = ""
        update = {
            "runner_state": "OBSERVING",
            "last_page": result.page,
            "last_error": result.unknown_reason or "",
            "last_seen_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
            "last_screenshot": shot_path,
        }
        before = self._last_pages.get(acc)
        self._last_pages[acc] = result.page
        self.store.update_account(acc, **update)
        if result.page != before:
            self.store.add_event(acc, "runner.page.changed", {
                "page": result.page,
                "confidence": result.confidence,
                "unknown_reason": result.unknown_reason,
                "matches": [
                    {"id": m.id, "score": round(m.score, 4), "roi": m.roi}
                    for m in result.matches
                ],
            })
        if result.page == "page_unknown" and before != "page_unknown":
            self.store.add_event(acc, "runner.page.unknown", {
                "reason": result.unknown_reason or "unknown page",
            })
        return {
            "acc": acc,
            "page": result.page,
            "confidence": result.confidence,
            "unknown_reason": result.unknown_reason,
            "screenshot": shot_path,
        }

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
            if a.get("mode") != "observe":
                # Phase 1 only supports observe; do not silently downgrade an
                # unsupported mode into actions.
                self.store.pause_safety(acc, f"unsupported mode: {a.get('mode')}")
                self.store.add_event(acc, "runner.safety_paused", {
                    "reason": f"unsupported mode: {a.get('mode')}"})
                await asyncio.sleep(1.0)
                continue
            try:
                await self.observe_once(acc)
            except asyncio.CancelledError:
                raise
            except Exception as e:  # noqa: BLE001
                reason = f"{type(e).__name__}: {e}"
                self.store.pause_safety(acc, reason[:500])
                self.store.add_event(acc, "runner.safety_paused", {
                    "reason": reason[:500], "phase": "observe"})
                continue
            await asyncio.sleep(random.uniform(self.observe_min_s, self.observe_max_s))

    async def run(self) -> None:
        self.store.heartbeat(os.getpid())
        self.store.add_event("__service__", "runner.service.started", {
            "pid": os.getpid(), "accounts": sorted(self.serials),
        })
        tasks = [asyncio.create_task(self._account_loop(acc))
                 for acc in self.serials]
        try:
            while not self._stop.is_set():
                self.store.heartbeat(os.getpid())
                await asyncio.sleep(2.0)
        finally:
            self._stop.set()
            for t in tasks:
                t.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)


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
