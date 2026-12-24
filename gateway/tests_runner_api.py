import json
import tempfile
from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient

from runner import api as RAPI
from runner import settings
from runner.store import RunnerStore


def _make_client(store, serials, asset_root, actions_enabled=False):
    old_store = RAPI._store
    old_serials = RAPI._serials
    old_asset = settings.ASSET_ROOT
    old_actions = settings.ACTIONS_ENABLED
    RAPI._store = lambda: store
    RAPI._serials = lambda: serials
    settings.ASSET_ROOT = str(asset_root)
    settings.ACTIONS_ENABLED = actions_enabled
    app = FastAPI()
    app.include_router(RAPI.router)
    return TestClient(app), (old_store, old_serials, old_asset, old_actions)


def _restore(old):
    RAPI._store, RAPI._serials, settings.ASSET_ROOT, settings.ACTIONS_ENABLED = old


def test_api_status_runs_and_approval_atomic():
    with tempfile.TemporaryDirectory() as d:
        root = Path(d)
        assets = root / "assets"; assets.mkdir()
        store = RunnerStore(root / "r.db")
        client, old = _make_client(store, {"A": "mock"}, assets)
        try:
            r = client.get("/api/runner/status")
            assert r.status_code == 200 and r.json()["actions_enabled"] is False
            r = client.post("/api/runner/accounts/A/start", json={"mode": "observe"})
            assert r.status_code == 200
            run_id = store.account("A")["run_id"]
            assert run_id
            assert client.get(f"/api/runner/runs/{run_id}").status_code == 200
            assert client.get("/api/runner/accounts/A/runs").json()["runs"]
            # Atomic decide: first approve succeeds, second is conflict.
            ap = store.create_approval("A", run_id=run_id, step_id="x",
                                       proposal={"action_id": "x"}, page="page_main",
                                       confidence=0.9, risk="low", ttl_s=300)
            r1 = client.post(f"/api/runner/accounts/A/approvals/{ap}",
                             json={"decision": "approve", "reason": "test"})
            assert r1.status_code == 200 and r1.json()["approval"]["status"] == "approved"
            r2 = client.post(f"/api/runner/accounts/A/approvals/{ap}",
                             json={"decision": "approve", "reason": "again"})
            assert r2.status_code == 409
            assert r2.json()["detail"]["code"] == "NOT_PENDING"
        finally:
            _restore(old)


def test_api_emergency_stop_invalidates_work():
    with tempfile.TemporaryDirectory() as d:
        root = Path(d)
        assets = root / "assets"; assets.mkdir()
        store = RunnerStore(root / "r.db")
        store.start_account("A", "assist")
        store.request_action("A", "x")
        ap = store.create_approval("A", run_id="r", step_id="x",
                                   proposal={"action_id": "x"}, page="page_main",
                                   confidence=0.9, risk="low", ttl_s=300)
        store.update_account("A", runner_state="WAITING_APPROVAL")
        client, old = _make_client(store, {"A": "mock"}, assets)
        try:
            r = client.post("/api/runner/emergency-stop", json={"reason": "api test"})
            assert r.status_code == 200 and r.json()["emergency_stop"] is True
            assert store.approval(ap)["status"] == "expired"
            assert store.pending_request("A") is None
            assert store.account("A")["runner_state"] == "PAUSED_SAFETY"
            r = client.post("/api/runner/emergency-resume", json={})
            assert r.status_code == 200 and r.json()["emergency_stop"] is False
            assert store.pending_approval("A") is None
        finally:
            _restore(old)


def test_api_playbook_start_requires_assist_and_actions():
    with tempfile.TemporaryDirectory() as d:
        root = Path(d)
        assets = root / "assets"; assets.mkdir()
        (assets / "actions.json").write_text(json.dumps({"actions": []}))
        (assets / "playbooks.json").write_text(json.dumps({"playbooks": []}))
        store = RunnerStore(root / "r.db")
        store.start_account("A", "assist")
        client, old = _make_client(store, {"A": "mock"}, assets, actions_enabled=True)
        try:
            r = client.get("/api/runner/playbooks")
            assert r.status_code == 200 and r.json()["actions_enabled"] is True
            r = client.post("/api/runner/accounts/A/playbook/start",
                            json={"playbook_id": "missing"})
            assert r.status_code == 404
            r = client.post("/api/runner/accounts/A/actions/request",
                            json={"action_id": "missing"})
            assert r.status_code == 404
        finally:
            _restore(old)


def test_api_runner_token_auth():
    import os
    with tempfile.TemporaryDirectory() as d:
        root = Path(d)
        assets = root / "assets"; assets.mkdir()
        store = RunnerStore(root / "r.db")
        client, old = _make_client(store, {"A": "mock"}, assets)
        os.environ["OAS_RUNNER_TOKEN"] = "secret-test"
        try:
            assert client.get("/api/runner/status").status_code == 401
            assert client.get("/api/runner/status",
                              headers={"X-API-Token": "secret-test"}).status_code == 200
            assert client.get("/api/runner/status?token=secret-test").status_code == 200
            assert client.post("/api/runner/process", json={"enabled": True}).status_code == 401
            r = client.post("/api/runner/process", json={"enabled": False},
                            headers={"Authorization": "Bearer secret-test"})
            assert r.status_code == 200
        finally:
            os.environ.pop("OAS_RUNNER_TOKEN", None)
            _restore(old)


if __name__ == "__main__":
    for fn in [v for k, v in sorted(globals().items()) if k.startswith("test_")]:
        fn()
        print(f"✓ {fn.__name__}")
    print("all runner api tests passed")
