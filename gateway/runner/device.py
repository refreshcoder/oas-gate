"""Minimal ADB transport for the Runner.

Phase 0/1 only calls screenshot(). Input methods are present as explicit
interfaces but default to disabled; enabling them is a separate safety review.
"""
from __future__ import annotations

import asyncio
import os
import struct
import time
from dataclasses import dataclass
from pathlib import Path

from PIL import Image, ImageStat


class DeviceError(RuntimeError):
    pass


@dataclass
class Frame:
    width: int
    height: int
    image: Image.Image
    captured_at: float
    source: str = "adb_raw"

    def save_png(self, path: str | os.PathLike) -> None:
        p = Path(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        self.image.save(p, format="PNG")


def parse_screencap(data: bytes, *, allow_black: bool = False) -> Frame:
    """Parse Android raw screencap: 12-byte header + RGBA pixels.

    Validates dimensions and pixel length before creating an image. A truncated
    or text error response must never become a synthetic frame.
    """
    if not isinstance(data, (bytes, bytearray)) or len(data) < 12:
        raise DeviceError("screencap response too short")
    width, height, _fmt = struct.unpack("<III", bytes(data[:12]))
    if not (100 <= width <= 4096 and 100 <= height <= 4096):
        raise DeviceError(f"invalid screencap dimensions {width}x{height}")
    expected = width * height * 4
    if len(data) < expected + 12:
        raise DeviceError(
            f"truncated screencap: need {expected + 12}, got {len(data)}")
    # Some Android builds append extra header bytes; like OAS, use the last
    # exact pixel payload after the 12-byte header.
    pixels = bytes(data[-expected:])
    try:
        image = Image.frombytes("RGBA", (width, height), pixels)
    except Exception as e:  # noqa: BLE001
        raise DeviceError(f"invalid screencap pixels: {e}") from e
    if not allow_black:
        mean = ImageStat.Stat(image.convert("L")).mean[0]
        if mean < 0.5:
            raise DeviceError("black/blank screencap frame")
    return Frame(width=width, height=height, image=image, captured_at=time.time())


async def _run_exec(argv: list[str], timeout: float) -> tuple[int, bytes, bytes]:
    proc = await asyncio.create_subprocess_exec(
        *argv,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        out, err = await asyncio.wait_for(proc.communicate(), timeout=timeout)
    except asyncio.TimeoutError:
        try:
            proc.kill()
        except ProcessLookupError:
            pass
        await proc.wait()
        raise DeviceError(f"adb timeout after {timeout:.1f}s")
    return int(proc.returncode or 0), out or b"", err or b""


class AdbDevice:
    def __init__(self, serial: str, *, timeout: float = 5.0,
                 allow_actions: bool = False, allow_black: bool = False):
        self.serial = serial
        self.timeout = timeout
        self.allow_actions = allow_actions
        self.allow_black = allow_black

    async def screenshot(self) -> Frame:
        rc, out, err = await _run_exec(
            ["adb", "-s", self.serial, "exec-out", "screencap"], self.timeout)
        if rc != 0:
            raise DeviceError((err or out).decode("utf-8", "replace")[:300])
        return parse_screencap(out, allow_black=self.allow_black)

    async def tap(self, x: int, y: int) -> None:
        if not self.allow_actions:
            raise DeviceError("actions disabled in observe-only mode")
        if not (0 <= int(x) <= 4096 and 0 <= int(y) <= 4096):
            raise DeviceError("tap coordinates out of range")
        rc, out, err = await _run_exec(
            ["adb", "-s", self.serial, "shell", "input", "tap", str(int(x)), str(int(y))],
            self.timeout)
        if rc != 0:
            raise DeviceError((err or out).decode("utf-8", "replace")[:300])

    async def swipe(self, x1: int, y1: int, x2: int, y2: int,
                    duration_ms: int = 300) -> None:
        if not self.allow_actions:
            raise DeviceError("actions disabled in observe-only mode")
        rc, out, err = await _run_exec(
            ["adb", "-s", self.serial, "shell", "input", "swipe",
             str(int(x1)), str(int(y1)), str(int(x2)), str(int(y2)),
             str(int(duration_ms))], self.timeout)
        if rc != 0:
            raise DeviceError((err or out).decode("utf-8", "replace")[:300])

    async def back(self) -> None:
        if not self.allow_actions:
            raise DeviceError("actions disabled in observe-only mode")
        rc, out, err = await _run_exec(
            ["adb", "-s", self.serial, "shell", "input", "keyevent", "4"],
            self.timeout)
        if rc != 0:
            raise DeviceError((err or out).decode("utf-8", "replace")[:300])


class DeviceActor:
    """Serialize all device operations for one serial."""

    def __init__(self, device: AdbDevice | object):
        self.device = device
        self._lock = asyncio.Lock()

    @property
    def serial(self) -> str:
        return getattr(self.device, "serial", "mock")

    async def screenshot(self) -> Frame:
        async with self._lock:
            return await self.device.screenshot()

    async def tap(self, x: int, y: int) -> None:
        async with self._lock:
            await self.device.tap(x, y)

    async def back(self) -> None:
        async with self._lock:
            await self.device.back()

    async def swipe(self, x1: int, y1: int, x2: int, y2: int,
                    duration_ms: int = 300) -> None:
        async with self._lock:
            await self.device.swipe(x1, y1, x2, y2, duration_ms)


def discover_accounts(config_root: str | os.PathLike) -> dict[str, str]:
    """Return account -> serial from OAS config/*.json without loading OAS."""
    import json

    root = Path(config_root)
    cfg = root / "config"
    if not cfg.is_dir():
        return {}
    out: dict[str, str] = {}
    for fp in cfg.glob("*.json"):
        if fp.stem == "template" or fp.stem.startswith("meta_demon_state_"):
            continue
        try:
            data = json.loads(fp.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            continue
        if not isinstance(data, dict) or not isinstance(data.get("script"), dict):
            continue
        dev = (data.get("script") or {}).get("device") or {}
        serial = str(dev.get("serial") or (dev.get("emulator") or {}).get("serial") or "")
        if serial:
            out[fp.stem] = serial
    return out
