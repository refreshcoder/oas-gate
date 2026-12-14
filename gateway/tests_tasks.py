import json, tempfile
from pathlib import Path
from engine import tasks


def test_catalog_and_patch():
    with tempfile.TemporaryDirectory() as d:
        root = Path(d); (root / "config").mkdir()
        p = root / "config" / "A.json"
        p.write_text(json.dumps({"orochi": {"scheduler": {"enable": False, "next_run": "2023-01-01 00:00:00"}}}))
        assert tasks.list_tasks(root, "A")[0]["id"] == "orochi"
        r = tasks.patch_file(root, "A", "orochi", enabled=True, next_run="2026-12-15 08:00:00")
        assert r["enabled"] and r["next_run"] == "2026-12-15 08:00:00"
        assert json.loads(p.read_text())["orochi"]["scheduler"]["enable"] is True


if __name__ == "__main__":
    for fn in [v for k, v in sorted(globals().items()) if k.startswith("test_")]:
        fn(); print(f"✓ {fn.__name__}")
    print("all tasks tests passed")
