import tempfile
from pathlib import Path
from engine import oas_auto_update as A


def test_defaults():
    c = A.load_settings()
    assert c["remote"] == "upstream" and c["branch"] == "dev"
    assert c["at"]


def test_state_roundtrip():
    old = A.STATE
    with tempfile.TemporaryDirectory() as d:
        A.STATE = Path(d) / "state.json"
        try:
            A._save_last({"at": "x", "ok": True, "message": "m"})
            got = A.load_last()
            assert got and got["ok"] and got["history"][0]["message"] == "m"
        finally:
            A.STATE = old


def test_missing_root():
    old = A.STATE
    with tempfile.TemporaryDirectory() as d:
        A.STATE = Path(d) / "state.json"
        try:
            r = A.run(root=str(Path(d) / "missing"))
            assert not r["ok"] and "不存在" in r["error"]
        finally:
            A.STATE = old


if __name__ == "__main__":
    for fn in [v for k, v in sorted(globals().items()) if k.startswith("test_")]:
        fn()
        print(f"✓ {fn.__name__}")
    print("all oas_auto_update tests passed")
