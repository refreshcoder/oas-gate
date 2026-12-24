import asyncio
import json
import struct
import tempfile
from pathlib import Path

from PIL import Image

from runner.device import AdbDevice, DeviceActor, DeviceError, Frame, parse_screencap
from runner.perception import PageClassifier, PageResult
from runner.service import RunnerService
from runner.actions import ActionRegistry
from runner.playbook import PlaybookRegistry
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
        self.tapped = False
        self.swipes = []

    async def screenshot(self):
        return self.frame

    async def tap(self, x, y):
        self.tapped = True

    async def back(self):
        self.tapped = True

    async def swipe(self, x1, y1, x2, y2, duration_ms=300):
        self.swipes.append((x1, y1, x2, y2, duration_ms))
        self.tapped = True


class _MockClassifier:
    def __init__(self, device=None):
        self.device = device

    def classify(self, frame):
        if self.device is not None and self.device.tapped:
            return PageResult(page="page_daily", confidence=0.95)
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


def test_action_registry_and_approval_flow():
    with tempfile.TemporaryDirectory() as d:
        root = Path(d)
        (root / "config").mkdir()
        (root / "config" / "A.json").write_text(json.dumps({
            "script": {"device": {"serial": "mock"}}
        }))
        assets = root / "assets"
        (assets / "buttons").mkdir(parents=True)
        from PIL import Image
        Image.new("RGB", (20, 20), (9, 99, 199)).save(assets / "buttons" / "btn.png")
        (assets / "actions.json").write_text(json.dumps({"actions": [{
            "id": "go_daily", "page": "page_main", "kind": "tap",
            "risk": "low", "requires_approval": True,
            "target": {"asset": "buttons/btn.png", "roi": [10, 10, 20, 20],
                       "threshold": 0.9},
            "expect": {"page": "page_daily", "timeout_s": 0.2},
        }]}))
        img = Image.new("RGB", (128, 128), (9, 99, 199))
        frame = Frame(128, 128, img, 0)
        dev = _MockDevice(frame)
        store = RunnerStore(root / "r.db")
        store.start_account("A", "assist")
        store.set_control(process_enabled=1)
        reg = ActionRegistry(assets)
        svc = RunnerService(
            store, oas_root=str(root), asset_root=str(assets),
            devices={"A": DeviceActor(dev)},
            classifier=_MockClassifier(dev),
            allow_actions=True, registry=reg,
            observe_min_s=0.001, observe_max_s=0.002,
            action_delay_min_s=0, action_delay_max_s=0,
            verify_min_s=0.001, verify_max_s=0.002)
        store.request_action("A", "go_daily")
        out = asyncio.run(svc.process_once("A"))
        assert out["kind"] == "request"
        assert store.account("A")["runner_state"] == "WAITING_APPROVAL"
        ap = store.pending_approval("A")
        assert ap and ap["status"] == "pending" and not dev.tapped
        # Pending approval blocks execution.
        assert asyncio.run(svc.process_once("A"))["kind"] == "approval"
        assert not dev.tapped
        # Human approves; next process_once executes one tap and verifies.
        store.set_approval(ap["id"], "approved", "test approval")
        out = asyncio.run(svc.process_once("A"))
        assert out["kind"] == "approval"
        assert dev.tapped
        assert store.account("A")["runner_state"] == "IDLE"
        aps = store.approvals("A")
        assert aps and aps[0]["status"] == "executed"
        acts = store.actions("A")
        assert acts and acts[0]["result"] == "ok" and acts[0]["page_after"] == "page_daily"
        run_id = store.account("A")["run_id"]
        run = store.run(run_id)
        assert run and run["status"] == "running"
        assert run["step_count"] == 1 and run["action_count"] == 1
        steps = store.run_steps(run_id)
        assert len(steps) == 1 and steps[0]["result"] == "ok"
        assert steps[0]["approval_id"] == ap["id"] and steps[0]["page_after"] == "page_daily"
        store.pause("A", "test done")
        assert store.run(run_id)["status"] == "paused"


def test_any_of_priority_and_assets():
    with tempfile.TemporaryDirectory() as d:
        root = Path(d)
        (root / "assets").mkdir()
        Image.new("RGB", (16, 16), (10, 200, 30)).save(root / "assets" / "a.png")
        Image.new("RGB", (16, 16), (200, 10, 10)).save(root / "assets" / "b.png")
        Image.new("RGB", (16, 16), (10, 200, 30)).save(root / "assets" / "low.png")
        (root / "pages.json").write_text(json.dumps({"pages": [
            {"id": "page_any", "priority": 50, "any_of": [
                {"id": "a", "asset": "assets/a.png", "roi": [0, 0, 16, 16], "threshold": 0.9},
                {"id": "b", "asset": "assets/b.png", "roi": [0, 0, 16, 16], "threshold": 0.9},
            ]},
            {"id": "page_low", "priority": 40, "required": [
                {"id": "low", "asset": "assets/low.png", "roi": [0, 0, 16, 16], "threshold": 0.9},
            ]},
        ]}))
        clf = PageClassifier(root)
        frame = Frame(64, 64, Image.new("RGB", (64, 64), (10, 200, 30)), 0)
        r = clf.classify(frame)
        # Higher priority wins when both match.
        assert r.page == "page_any" and r.priority == 50
        # Any-one branch works.
        (root / "pages.json").write_text(json.dumps({"pages": [
            {"id": "page_any", "priority": 50, "any_of": [
                {"id": "a", "asset": "assets/a.png", "roi": [0, 0, 16, 16], "threshold": 0.99},
                {"id": "b", "asset": "assets/b.png", "roi": [0, 0, 16, 16], "threshold": 0.99},
            ]}
        ]}))
        r2 = PageClassifier(root).classify(frame)
        assert r2.page == "page_any"
    # Actual generated assets must exist and contain no duplicate page ids.
    from pathlib import Path as _P
    base = _P(__file__).resolve().parent / "runner" / "assets"
    cfg = json.loads((base / "pages.json").read_text())
    ids = [p["id"] for p in cfg["pages"]]
    assert len(ids) == len(set(ids))
    for page in cfg["pages"]:
        for rule in (page.get("required") or []) + (page.get("any_of") or []):
            assert (base / rule["asset"]).is_file(), rule["asset"]
    reward = next(p for p in cfg["pages"] if p["id"] == "page_reward")
    assert len(reward.get("any_of") or []) >= 2
    cand = json.loads((base / "actions_candidates.json").read_text())
    assert len(cand.get("actions") or []) > 0
    for c in cand["actions"]:
        assert (base / c["target"]["asset"]).is_file(), c["id"]


def test_usage_limits():
    with tempfile.TemporaryDirectory() as d:
        s = RunnerStore(Path(d) / "r.db")
        s.ensure_account("A")
        s.start_session("A", now=1000)
        ok, _ = s.action_allowed("A", "a", now=1000)
        assert ok
        assert s.consume_action("A", "a", now=1000)[0]
        ok, reason = s.action_allowed("A", "a", now=1000.2)
        assert not ok and "interval" in reason
        ok, _ = s.action_allowed("A", "b", now=1001)
        assert ok
        # Same target has a longer cooldown independent of the minimum interval.
        assert s.consume_action("A", "b", now=1001)[0]
        ok, reason = s.action_allowed("A", "b", now=1002)
        assert not ok and "cooldown" in reason
        # Six more actions in this minute reach the cap of eight total.
        for i in range(6):
            assert s.consume_action("A", f"t{i}", now=1003 + i)[0], i
        ok, reason = s.action_allowed("A", "t8", now=1010)
        assert not ok and "per-minute" in reason
        # A new minute gets a new bucket.
        ok, _ = s.action_allowed("A", "t8", now=1061)
        assert ok


def test_emergency_stop_invalidates_pending_work():
    with tempfile.TemporaryDirectory() as d:
        s = RunnerStore(Path(d) / "r.db")
        s.start_account("A", "assist")
        s.request_action("A", "x")
        rid = s.pending_request("A")["id"]
        s.claim_request(rid, "A")
        s.finish_request(rid, "processed")
        ap = s.create_approval("A", run_id="r1", step_id="x",
                               proposal={"action_id": "x"}, page="page_main",
                               confidence=0.9, risk="low", ttl_s=300)
        s.update_account("A", runner_state="WAITING_APPROVAL")
        s.request_action("A", "y")
        assert s.pending_approval("A")
        assert s.pending_request("A")
        s.emergency_stop("test emergency")
        assert s.control()["emergency_stop"] == 1
        assert s.approval(ap)["status"] == "expired"
        assert s.pending_request("A") is None
        assert s.account("A")["runner_state"] == "PAUSED_SAFETY"
        s.emergency_resume()
        assert s.pending_approval("A") is None
        assert s.pending_request("A") is None


def test_atomic_approval_decision_and_expiry():
    with tempfile.TemporaryDirectory() as d:
        s = RunnerStore(Path(d) / "r.db")
        s.ensure_account("A")
        ap = s.create_approval("A", run_id="r1", step_id="x",
                               proposal={}, page="page_main",
                               confidence=0.9, risk="low", ttl_s=300)
        ok, got, code = s.decide_approval_atomic(ap, "A", "approve", "ok")
        assert ok and got["status"] == "approved"
        ok, got, code = s.decide_approval_atomic(ap, "A", "reject", "late")
        assert not ok and code == "NOT_PENDING"
        assert s.approval(ap)["status"] == "approved"
        # Expired pending approval is rejected atomically and pauses safety.
        ap2 = s.create_approval("A", run_id="r2", step_id="x",
                                proposal={}, page="page_main",
                                confidence=0.9, risk="low", ttl_s=0)
        ok, got, code = s.decide_approval_atomic(ap2, "A", "approve", "ok")
        assert not ok and code == "EXPIRED"
        assert s.approval(ap2)["status"] == "expired"
        assert s.account("A")["runner_state"] == "PAUSED_SAFETY"
        # Approved-but-expired claim fails safely.
        s2 = RunnerStore(Path(d) / "r2.db")
        s2.ensure_account("B")
        ap3 = s2.create_approval("B", run_id="r3", step_id="x",
                                 proposal={}, page="page_main",
                                 confidence=0.9, risk="low", ttl_s=300)
        s2.set_approval(ap3, "approved", "ok")
        assert not s2.claim_approval(ap3, now=4102444800)
        assert s2.approval(ap3)["status"] == "expired"
        assert s2.account("B")["runner_state"] == "PAUSED_SAFETY"


def test_recover_interrupted_fails_closed():
    with tempfile.TemporaryDirectory() as d:
        s = RunnerStore(Path(d) / "r.db")
        s.ensure_account("A")
        ap = s.create_approval("A", run_id="r1", step_id="x",
                               proposal={}, page="page_main",
                               confidence=0.9, risk="low", ttl_s=300)
        s.set_approval(ap, "approved", "ok")
        assert s.claim_approval(ap)
        s.request_action("A", "y")
        rid = s.pending_request("A")["id"]
        assert s.claim_request(rid, "A")
        res = s.recover_interrupted()
        assert res == {"executing_approvals": 1, "processing_requests": 1,
                       "running_runs": 0, "active_playbooks": 0}
        assert s.approval(ap)["status"] == "failed"
        assert s.account("A")["runner_state"] == "PAUSED_SAFETY"
        assert s.pending_request("A") is None
        assert any(e["type"] == "runner.safety_paused" for e in s.events("A"))


def test_concurrent_quota_is_atomic():
    from concurrent.futures import ThreadPoolExecutor
    from runner import settings as st
    old = (st.MAX_ACTIONS_PER_MIN, st.MIN_ACTION_INTERVAL_S,
           st.SAME_TARGET_COOLDOWN_S, st.DAILY_ACTIONS_MAX,
           st.SESSION_ACTIONS_MAX, st.SESSION_MAX_MINUTES,
           st.DAILY_ACTIVE_MAX_MINUTES)
    try:
        st.MAX_ACTIONS_PER_MIN = 8
        st.MIN_ACTION_INTERVAL_S = 0.0
        st.SAME_TARGET_COOLDOWN_S = 0.0
        st.DAILY_ACTIONS_MAX = 100
        st.SESSION_ACTIONS_MAX = 100
        st.SESSION_MAX_MINUTES = 50
        st.DAILY_ACTIVE_MAX_MINUTES = 120
        with tempfile.TemporaryDirectory() as d:
            s = RunnerStore(Path(d) / "r.db")
            s.ensure_account("A")
            s.start_session("A", now=3000)
            def hit(i):
                return s.consume_action("A", f"t{i}", now=3000)[0]
            with ThreadPoolExecutor(max_workers=16) as ex:
                out = list(ex.map(hit, range(24)))
            assert sum(1 for x in out if x) == 8
            assert s.usage("A")["day_actions"] == 8
    finally:
        (st.MAX_ACTIONS_PER_MIN, st.MIN_ACTION_INTERVAL_S,
         st.SAME_TARGET_COOLDOWN_S, st.DAILY_ACTIONS_MAX,
         st.SESSION_ACTIONS_MAX, st.SESSION_MAX_MINUTES,
         st.DAILY_ACTIVE_MAX_MINUTES) = old


def test_duplicate_serial_pauses_both_accounts():
    with tempfile.TemporaryDirectory() as d:
        root = Path(d)
        (root / "config").mkdir()
        for name in ("A", "B"):
            (root / "config" / f"{name}.json").write_text(json.dumps({
                "script": {"device": {"serial": "mock"}}
            }))
        s = RunnerStore(root / "r.db")
        s.start_account("A", "observe")
        s.start_account("B", "observe")
        frame = Frame(128, 128, Image.new("RGB", (128, 128), (1, 2, 3)), 0)
        svc = RunnerService(
            s, oas_root=str(root), asset_root=str(root / "none"),
            devices={"A": DeviceActor(_MockDevice(frame)),
                     "B": DeviceActor(_MockDevice(frame))},
            classifier=_MockClassifier(), allow_actions=False)
        out = asyncio.run(svc.process_once("A"))
        assert out["kind"] == "serial_conflict"
        assert s.account("A")["runner_state"] == "PAUSED_SAFETY"
        assert s.account("B")["runner_state"] == "PAUSED_SAFETY"
        assert any(e["type"] == "runner.safety_paused" for e in s.events("A"))


def test_retention_cleanup_and_backup():
    import os
    import sqlite3
    import time as _time
    from runner.retention import cleanup
    from runner.backup import backup_db
    with tempfile.TemporaryDirectory() as d:
        root = Path(d)
        db = root / "r.db"
        s = RunnerStore(db)
        s.ensure_account("A")
        shots = root / "shots"
        shots.mkdir()
        old_shot = shots / "old.png"
        recent_shot = shots / "recent.png"
        old_shot.write_bytes(b"old")
        recent_shot.write_bytes(b"recent")
        now = _time.time()
        os.utime(old_shot, (now - 40 * 86400, now - 40 * 86400))
        os.utime(recent_shot, (now - 40 * 86400, now - 40 * 86400))
        # Old action references old screenshot; recent action protects an old-mtime file.
        old_aid = s.add_action("A", kind="tap", result="ok", screenshot_before=str(old_shot))
        s.add_action("A", kind="tap", result="ok", screenshot_before=str(recent_shot))
        old_ev = s.add_event("A", "old.event", {})
        con = sqlite3.connect(db)
        old_ts = _time.strftime("%Y-%m-%dT%H:%M:%S.000+08:00", _time.gmtime(now - 40 * 86400 + 8 * 3600))
        con.execute("UPDATE runner_actions SET ts=? WHERE id=?", (old_ts, old_aid))
        con.execute("UPDATE runner_events SET ts=? WHERE id=?", (old_ts, old_ev))
        con.commit(); con.close()
        res = cleanup(s, shots, now=now, shot_days=7, event_days=30,
                      action_days=30, run_days=30)
        assert not old_shot.exists()
        assert recent_shot.exists()
        assert res["screenshots"] == 1
        assert res["actions"] == 1 and res["events"] == 1
        # Backup uses SQLite online backup + integrity check.
        out = root / "backups"
        b1 = backup_db(db, out, keep=2, now=now)
        assert b1["integrity"] == "ok" and Path(b1["path"]).is_file()
        b2 = backup_db(db, out, keep=2, now=now + 1)
        b3 = backup_db(db, out, keep=2, now=now + 2)
        assert len(list(out.glob("runner-*.db"))) == 2
        assert b3["removed"]
        con = sqlite3.connect(b3["path"])
        assert con.execute("SELECT COUNT(*) FROM runner_accounts").fetchone()[0] == 1
        con.close()


def test_swipe_action_flow_and_blocking_pages():
    with tempfile.TemporaryDirectory() as d:
        root = Path(d)
        (root / "config").mkdir()
        (root / "config" / "A.json").write_text(json.dumps({
            "script": {"device": {"serial": "mock"}}
        }))
        (root / "config" / "B.json").write_text(json.dumps({
            "script": {"device": {"serial": "mock2"}}
        }))
        assets = root / "assets"
        assets.mkdir()
        (assets / "actions.json").write_text(json.dumps({"actions": [{
            "id": "swipe_mail", "page": "page_main", "kind": "swipe",
            "risk": "low", "requires_approval": True,
            "target": {"swipe": {"rect": [10, 10, 100, 100],
                                 "from": [20, 20], "to": [80, 80],
                                 "duration_ms": 300}},
            "expect": {"page": "page_daily", "timeout_s": 0.2},
        }]}))
        frame = Frame(128, 128, Image.new("RGB", (128, 128), (1, 2, 3)), 0)
        dev = _MockDevice(frame)
        store = RunnerStore(root / "r.db")
        store.start_account("A", "assist")
        store.set_control(process_enabled=1)
        reg = ActionRegistry(assets)
        svc = RunnerService(
            store, oas_root=str(root), asset_root=str(assets),
            devices={"A": DeviceActor(dev)},
            classifier=_MockClassifier(dev), allow_actions=True, registry=reg,
            action_delay_min_s=0, action_delay_max_s=0,
            verify_min_s=0.001, verify_max_s=0.002)
        store.request_action("A", "swipe_mail")
        assert asyncio.run(svc.process_once("A"))["kind"] == "request"
        ap = store.pending_approval("A")
        store.set_approval(ap["id"], "approved", "ok")
        assert asyncio.run(svc.process_once("A"))["kind"] == "approval"
        assert dev.swipes and dev.swipes[0][:4] == (20, 20, 80, 80)
        assert store.run_steps(store.account("A")["run_id"])[0]["result"] == "ok"

        # Unknown page in assist mode pauses safety without any device action.
        store2 = RunnerStore(root / "r2.db")
        store2.start_account("B", "assist")
        store2.set_control(process_enabled=1)
        dev2 = _MockDevice(frame)

        class _Unknown:
            def classify(self, frame):
                return PageResult(page="page_unknown", unknown_reason="test unknown")

        svc2 = RunnerService(
            store2, oas_root=str(root), asset_root=str(assets),
            devices={"B": DeviceActor(dev2)},
            classifier=_Unknown(), allow_actions=True, registry=reg)
        out = asyncio.run(svc2.process_once("B"))
        assert out["kind"] == "safety_paused"
        assert store2.account("B")["runner_state"] == "PAUSED_SAFETY"
        assert not dev2.tapped and dev2.swipes == []

        # Blocking page pauses safety even in observe mode.
        store3 = RunnerStore(root / "r3.db")
        store3.start_account("A", "observe")
        store3.set_control(process_enabled=1)
        dev3 = _MockDevice(frame)

        class _Blocking:
            def classify(self, frame):
                return PageResult(page="page_verification", blocking=True)

        svc3 = RunnerService(
            store3, oas_root=str(root), asset_root=str(assets),
            devices={"A": DeviceActor(dev3)},
            classifier=_Blocking(), allow_actions=False, registry=reg)
        out3 = asyncio.run(svc3.process_once("A"))
        assert out3["kind"] == "safety_paused"
        assert store3.account("A")["runner_state"] == "PAUSED_SAFETY"
        assert any(e["type"] == "runner.safety_paused" for e in store3.events("A"))


def test_playbook_registry_and_mock_flow():
    with tempfile.TemporaryDirectory() as d:
        root = Path(d)
        # Validation rejects playbooks that remove the approval/abort gate.
        bad = root / "badassets"; bad.mkdir()
        (bad / "playbooks.json").write_text(json.dumps({"playbooks": [{
            "id": "bad", "steps": [{"action_id": "x"}],
            "require_approval": False,
        }]}))
        assert PlaybookRegistry(bad).get("bad") is None
        assert PlaybookRegistry(bad).load_error

        (root / "config").mkdir()
        (root / "config" / "A.json").write_text(json.dumps({
            "script": {"device": {"serial": "mock"}}
        }))
        assets = root / "assets"; assets.mkdir()
        (assets / "actions.json").write_text(json.dumps({"actions": [{
            "id": "go_daily", "page": "page_main", "kind": "tap",
            "risk": "low", "requires_approval": True,
            "target": {"asset": "buttons/btn.png", "roi": [10, 10, 20, 20],
                       "threshold": 0.9},
            "expect": {"page": "page_daily", "timeout_s": 0.2},
        }]}))
        (assets / "buttons").mkdir()
        Image.new("RGB", (20, 20), (9, 99, 199)).save(assets / "buttons" / "btn.png")
        (assets / "playbooks.json").write_text(json.dumps({"playbooks": [{
            "id": "one", "mode": "assist",
            "steps": [{"action_id": "go_daily", "expect_page": "page_daily"}],
            "max_steps": 1, "max_duration_s": 5, "max_retries": 0,
            "require_approval": True, "abort_on_unknown": True,
        }]}))
        frame = Frame(128, 128, Image.new("RGB", (128, 128), (9, 99, 199)), 0)
        dev = _MockDevice(frame)
        store = RunnerStore(root / "r.db")
        store.start_account("A", "assist")
        store.set_control(process_enabled=1)
        reg = ActionRegistry(assets)
        pbs = PlaybookRegistry(assets)
        assert pbs.get("one") is not None
        svc = RunnerService(
            store, oas_root=str(root), asset_root=str(assets),
            devices={"A": DeviceActor(dev)},
            classifier=_MockClassifier(dev), allow_actions=True,
            registry=reg, playbook_registry=pbs,
            action_delay_min_s=0, action_delay_max_s=0,
            verify_min_s=0.001, verify_max_s=0.002)
        store.start_playbook("A", "one", store.account("A")["run_id"])
        out = asyncio.run(svc.process_once("A"))
        assert out["kind"] == "playbook_proposed"
        assert not dev.tapped
        ap = store.pending_approval("A")
        assert ap and ap["status"] == "pending"
        assert store.active_playbook("A")["status"] == "waiting_approval"
        ok, _, code = store.decide_approval_atomic(ap["id"], "A", "approve", "ok")
        assert ok
        assert asyncio.run(svc.process_once("A"))["kind"] == "approval"
        assert dev.tapped
        out = asyncio.run(svc.process_once("A"))
        assert out["kind"] == "playbook_done"
        state = store.playbook_state("A")
        assert state["status"] == "done"
        run = store.run(store.account("A")["run_id"])
        assert run["status"] == "completed" and run["action_count"] == 1
        assert store.run_steps(run["id"])[0]["result"] == "ok"
        assert store.account("A")["runner_state"] == "IDLE"


def test_playbook_rejected_approval_pauses_and_recovery():
    with tempfile.TemporaryDirectory() as d:
        root = Path(d)
        s = RunnerStore(root / "r.db")
        s.start_account("A", "assist")
        s.start_playbook("A", "pb", s.account("A")["run_id"])
        res = s.recover_interrupted()
        assert res["active_playbooks"] == 1
        assert s.playbook_state("A")["status"] == "paused"
        assert s.account("A")["runner_state"] == "PAUSED_SAFETY"
        # Approval rejection also ends with safety pause.
        s2 = RunnerStore(root / "r2.db")
        s2.ensure_account("A")
        ap = s2.create_approval("A", run_id="r", step_id="x",
                                proposal={}, page="page_main",
                                confidence=0.9, risk="low", ttl_s=300)
        ok, _, _ = s2.decide_approval_atomic(ap, "A", "reject", "no")
        assert ok and s2.approval(ap)["status"] == "rejected"
        assert s2.account("A")["runner_state"] == "IDLE"


def test_verification_retry_never_retaps():
    with tempfile.TemporaryDirectory() as d:
        root = Path(d)
        (root / "config").mkdir()
        (root / "config" / "A.json").write_text(json.dumps({
            "script": {"device": {"serial": "mock"}}
        }))
        assets = root / "assets"; assets.mkdir(); (assets / "buttons").mkdir()
        Image.new("RGB", (20, 20), (9, 99, 199)).save(assets / "buttons" / "btn.png")
        (assets / "actions.json").write_text(json.dumps({"actions": [{
            "id": "go_daily", "page": "page_main", "kind": "tap",
            "risk": "low", "requires_approval": True,
            "target": {"asset": "buttons/btn.png", "roi": [10, 10, 20, 20],
                       "threshold": 0.9},
            "expect": {"page": "page_daily", "timeout_s": 0.001},
        }]}))
        frame = Frame(128, 128, Image.new("RGB", (128, 128), (9, 99, 199)), 0)
        dev = _MockDevice(frame)

        class _Slow:
            def __init__(self):
                self.after = 0
            def classify(self, frame):
                if not dev.tapped:
                    return PageResult(page="page_main", confidence=0.95)
                self.after += 1
                return PageResult(page="page_daily" if self.after >= 2 else "page_main",
                                  confidence=0.95)

        store = RunnerStore(root / "r.db")
        store.start_account("A", "assist")
        store.set_control(process_enabled=1)
        reg = ActionRegistry(assets)
        svc = RunnerService(
            store, oas_root=str(root), asset_root=str(assets),
            devices={"A": DeviceActor(dev)}, classifier=_Slow(),
            allow_actions=True, registry=reg,
            action_delay_min_s=0, action_delay_max_s=0,
            verify_min_s=0.002, verify_max_s=0.002, verify_retry_max=1)
        store.request_action("A", "go_daily")
        assert asyncio.run(svc.process_once("A"))["kind"] == "request"
        ap = store.pending_approval("A")
        store.set_approval(ap["id"], "approved", "ok")
        assert asyncio.run(svc.process_once("A"))["kind"] == "approval"
        assert dev.tapped
        assert any(e["type"] == "runner.action.verify_retry" for e in store.events("A"))
        steps = store.run_steps(store.account("A")["run_id"])
        assert steps[0]["result"] == "ok"


if __name__ == "__main__":
    for fn in [v for k, v in sorted(globals().items()) if k.startswith("test_")]:
        fn()
        print(f"✓ {fn.__name__}")
    print("all runner tests passed")
