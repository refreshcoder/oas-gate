import asyncio
import json
import struct
import tempfile
from pathlib import Path

from PIL import Image

from runner.device import AdbDevice, DeviceActor, DeviceError, Frame, parse_screencap
from runner.perception import PageClassifier, PageResult
from runner.service import RunnerService
from runner.store import RunnerStore


def _raw_frame(width=128, height=128, color=(120, 130, 140, 255)):
    return struct.pack("<III", width, height, 1) + bytes(color) * (width * height)


def test_store_state_machine():
    with tempfile.TemporaryDirectory() as d:
        s = RunnerStore(Path(d) / "r.db")
        assert s.control()["process_enabled"] == 0
        assert s.ensure_account("A")["runner_state"] == "DISABLED"
        a = s.start_observe("A")
        assert a["enabled"] == 1 and a["mode"] == "observe"
        s.pause("A")
        assert s.account("A")["runner_state"] == "PAUSED_MANUAL"
        s.resume("A")
        assert s.account("A")["runner_state"] == "IDLE"
        s.pause_safety("A", "unknown page")
        try:
            s.resume("A")
            raise AssertionError("PAUSED_SAFETY must not resume normally")
        except ValueError:
            pass
        s.safety_resume("A", "checked screenshot")
        assert s.account("A")["runner_state"] == "IDLE"
        s.emergency_stop("test")
        assert s.control()["emergency_stop"] == 1
        s.emergency_resume()
        assert s.control()["emergency_stop"] == 0


def test_raw_screencap_validation():
    f = parse_screencap(_raw_frame())
    assert (f.width, f.height) == (128, 128)
    assert f.image.size == (128, 128)
    for bad in (b"", b"error text", _raw_frame()[:200]):
        try:
            parse_screencap(bad)
            raise AssertionError("bad frame accepted")
        except DeviceError:
            pass
    black = parse_screencap(_raw_frame(color=(0, 0, 0, 255)), allow_black=True)
    assert black.image.size == (128, 128)
    try:
        parse_screencap(_raw_frame(color=(0, 0, 0, 255)))
        raise AssertionError("black frame accepted")
    except DeviceError:
        pass


def test_page_classifier_pillow():
    with tempfile.TemporaryDirectory() as d:
        root = Path(d)
        (root / "assets").mkdir()
        img = Image.new("RGB", (32, 24), (10, 200, 30))
        img.save(root / "assets" / "main.png")
        (root / "pages.json").write_text(json.dumps({
            "pages": [{
                "id": "page_main",
                "required": [{"id": "main", "asset": "assets/main.png",
                              "roi": [0, 0, 32, 24], "threshold": 0.9}],
            }]
        }))
        clf = PageClassifier(root)
        frame = Frame(128, 128, Image.new("RGB", (128, 128), (10, 200, 30)), 0)
        r = clf.classify(frame)
        assert r.page == "page_main" and r.confidence > 0.99
        other = Frame(128, 128, Image.new("RGB", (128, 128), (200, 10, 10)), 0)
        r2 = clf.classify(other)
        assert r2.page == "page_unknown"


class _MockDevice:
    serial = "mock"

    def __init__(self, frame):
        self.frame = frame

    async def screenshot(self):
        return self.frame


class _MockClassifier:
    def classify(self, frame):
        return PageResult(page="page_main", confidence=0.95)


def test_observe_once_has_no_actions():
    with tempfile.TemporaryDirectory() as d:
        root = Path(d)
        (root / "config").mkdir()
        (root / "config" / "A.json").write_text(json.dumps({
            "script": {"device": {"serial": "mock"}}
        }))
        store = RunnerStore(root / "r.db")
        store.start_observe("A")
        store.set_control(process_enabled=1)
        frame = Frame(128, 128, Image.new("RGB", (128, 128), (1, 2, 3)), 0)
        svc = RunnerService(
            store, oas_root=str(root), asset_root=str(root / "none"),
            devices={"A": DeviceActor(_MockDevice(frame))},
            classifier=_MockClassifier(), observe_min_s=0.01, observe_max_s=0.02)
        out = asyncio.run(svc.observe_once("A"))
        assert out["page"] == "page_main"
        a = store.account("A")
        assert a["runner_state"] == "OBSERVING" and a["last_page"] == "page_main"
        assert store.actions("A") == []
        assert any(e["type"] == "runner.page.changed" for e in store.events("A"))


def test_actions_disabled_by_default():
    dev = AdbDevice("mock")
    try:
        asyncio.run(dev.tap(1, 2))
        raise AssertionError("tap allowed in observe-only mode")
    except DeviceError:
        pass


if __name__ == "__main__":
    for fn in [v for k, v in sorted(globals().items()) if k.startswith("test_")]:
        fn()
        print(f"✓ {fn.__name__}")
    print("all runner tests passed")
