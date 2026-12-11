"""OAS 外部补丁栈：status / apply / hash / base 不匹配。"""
import hashlib
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, '.')
from engine import oas_patches as P  # noqa: E402


def git(*args, cwd):
    p = subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True)
    assert p.returncode == 0, (args, p.stderr)
    return p.stdout.strip()


def make_repo():
    root = Path(tempfile.mkdtemp(prefix="patchrepo-"))
    git("init", "-q", "-b", "dev", cwd=root)
    git("config", "user.email", "t@t", cwd=root)
    git("config", "user.name", "t", cwd=root)
    (root / "a.txt").write_text("base\n", encoding="utf-8")
    git("add", ".", cwd=root)
    git("commit", "-qm", "base", cwd=root)
    base = git("rev-parse", "HEAD", cwd=root)
    (root / "a.txt").write_text("base\npatch\n", encoding="utf-8")
    patch = git("diff", cwd=root) + "\n"
    base_tree = git("rev-parse", "HEAD", cwd=root)
    git("reset", "--hard", base_tree, cwd=root)
    return root, base, patch


def make_manifest(base: str, patch_text: str, *, bad_hash=False):
    d = Path(tempfile.mkdtemp(prefix="patches-"))
    pf = d / "0001-test.patch"
    pf.write_text(patch_text, encoding="utf-8")
    digest = hashlib.sha256(pf.read_bytes()).hexdigest()
    m = {
        "schema": 1,
        "base": {"remote": "upstream", "branch": "dev", "commit": base},
        "patches": [{
            "file": pf.name,
            "sha256": "0" * 64 if bad_hash else digest,
            "description": "test patch",
            "touches": ["a.txt"],
        }],
    }
    (d / "manifest.json").write_text(json.dumps(m), encoding="utf-8")
    return d


def test_apply_and_status_roundtrip():
    root, base, patch = make_repo()
    d = make_manifest(base, patch)
    old = os.environ.get("OAS_PATCHES_DIR")
    os.environ["OAS_PATCHES_DIR"] = str(d)
    try:
        st = P.status(str(root))
        assert st["ok"] and st["state"] == "clean", st
        r = P.apply(str(root))
        assert r["ok"] and r["state"] == "applied", r
        assert (root / "a.txt").read_text(encoding="utf-8") == "base\npatch\n"
        st2 = P.status(str(root))
        assert st2["state"] == "applied" and st2["applied"] == 1, st2
        # 已应用时幂等
        r2 = P.apply(str(root))
        assert r2["ok"] and r2["message"], r2
    finally:
        if old is None:
            os.environ.pop("OAS_PATCHES_DIR", None)
        else:
            os.environ["OAS_PATCHES_DIR"] = old


def test_unmanaged_head_refused():
    root, base, patch = make_repo()
    (root / "a.txt").write_text("other\n", encoding="utf-8")
    git("commit", "-qam", "other", cwd=root)
    d = make_manifest(base, patch)
    old = os.environ.get("OAS_PATCHES_DIR")
    os.environ["OAS_PATCHES_DIR"] = str(d)
    try:
        st = P.status(str(root))
        assert st["state"] == "unmanaged", st
        r = P.apply(str(root))
        assert not r["ok"], r
    finally:
        if old is None:
            os.environ.pop("OAS_PATCHES_DIR", None)
        else:
            os.environ["OAS_PATCHES_DIR"] = old


def test_hash_mismatch_rejected():
    root, base, patch = make_repo()
    d = make_manifest(base, patch, bad_hash=True)
    old = os.environ.get("OAS_PATCHES_DIR")
    os.environ["OAS_PATCHES_DIR"] = str(d)
    try:
        st = P.status(str(root))
        assert not st["ok"] and "哈希" in st["error"], st
    finally:
        if old is None:
            os.environ.pop("OAS_PATCHES_DIR", None)
        else:
            os.environ["OAS_PATCHES_DIR"] = old


def test_checkout_version_with_patches():
    from engine import oas_service as S

    root, base, patch = make_repo()
    d = make_manifest(base, patch)
    old_patch = os.environ.get("OAS_PATCHES_DIR")
    old_service = os.environ.get("OAS_SERVICE_FILE")
    os.environ["OAS_PATCHES_DIR"] = str(d)
    os.environ["OAS_SERVICE_FILE"] = str(Path(tempfile.mkdtemp()) / "service.json")
    try:
        cfg = {"path": str(root), "container": "x", "remote": "origin",
               "branch": "dev", "token": "t", "history": []}
        r = S.checkout_version(cfg, base, restart=False, server_url=None,
                               idle=True, use_patches=True)
        assert r["ok"], r
        assert r["switched"]["patches"]["state"] == "applied", r
        assert P.status(str(root))["state"] == "applied"
    finally:
        if old_patch is None:
            os.environ.pop("OAS_PATCHES_DIR", None)
        else:
            os.environ["OAS_PATCHES_DIR"] = old_patch
        if old_service is None:
            os.environ.pop("OAS_SERVICE_FILE", None)
        else:
            os.environ["OAS_SERVICE_FILE"] = old_service


if __name__ == "__main__":
    for fn in [v for k, v in sorted(globals().items()) if k.startswith("test_")]:
        fn()
        print(f"✓ {fn.__name__}")
    print("all patch tests passed")
