"""OAS 版本管理：tag/commit 切换、历史记录、脏工作区拒绝。"""
import os
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, '.')
from engine import oas_service as S  # noqa: E402

TMP = Path(tempfile.mkdtemp())
os.environ["OAS_SERVICE_FILE"] = str(TMP / "service.json")


def git(*args, cwd):
    p = subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True)
    assert p.returncode == 0, (args, p.stderr)
    return p.stdout.strip()


def make_repo():
    root = Path(tempfile.mkdtemp(prefix="oasrepo-"))
    git("init", "-q", "-b", "local-patches", cwd=root)
    git("config", "user.email", "t@t", cwd=root)
    git("config", "user.name", "t", cwd=root)
    (root / "a.txt").write_text("1", encoding="utf-8")
    git("add", ".", cwd=root)
    git("commit", "-qm", "first", cwd=root)
    git("tag", "v1", cwd=root)
    (root / "a.txt").write_text("2", encoding="utf-8")
    git("commit", "-qam", "second", cwd=root)
    return root


def cfg_for(root):
    return {"path": str(root), "container": "x", "remote": "origin",
            "branch": "local-patches", "token": "t", "history": []}


def test_repo_state_and_tags():
    root = make_repo()
    cfg = cfg_for(root)
    st = S.repo_state(cfg)
    assert st["ok"] and st["branch"] == "local-patches" and not st["dirty"]
    ts = S.tags(cfg)
    assert ts and ts[0]["ref"] == "v1"


def test_checkout_tag_records_history():
    root = make_repo()
    cfg = cfg_for(root)
    head2 = S._git_out(cfg, "rev-parse", "HEAD")
    r = S.checkout_version(cfg, "v1", restart=False, server_url=None,
                           idle=True, force=False)
    assert r["ok"], r
    assert r["switched"]["detached"] is True
    assert S._git_out(cfg, "rev-parse", "HEAD") != head2
    assert cfg["history"] and cfg["history"][0]["action"] == "switch"
    # 回滚（切回原 commit）应成功
    r2 = S.checkout_version(cfg, head2, restart=False, server_url=None,
                            idle=True, force=False)
    assert r2["ok"], r2
    assert S._git_out(cfg, "rev-parse", "HEAD") == head2


def test_checkout_refuses_dirty():
    root = make_repo()
    cfg = cfg_for(root)
    (root / "a.txt").write_text("dirty", encoding="utf-8")
    r = S.checkout_version(cfg, "v1", restart=False, server_url=None,
                           idle=True, force=False)
    assert not r["ok"] and "未提交" in r["error"]


def test_checkout_refuses_busy():
    root = make_repo()
    cfg = cfg_for(root)
    r = S.checkout_version(cfg, "v1", restart=False, server_url=None,
                           idle=False, force=False)
    assert not r["ok"] and "正在运行" in r["error"]


def test_update_refuses_detached_head():
    root = make_repo()
    cfg = cfg_for(root)
    S.checkout_version(cfg, "v1", restart=False, server_url=None, idle=True)
    r = S.update(cfg, "origin", "local-patches", restart=False, server_url=None,
                 idle=True)
    assert not r["ok"] and "detached" in r["error"]


def test_versions_requires_remote_ref():
    root = make_repo()
    cfg = cfg_for(root)
    r = S.versions(cfg, "origin", "local-patches")  # 没有 origin
    assert not r["ok"] and "远端引用不存在" in r["error"]


if __name__ == "__main__":
    fns = [(k, v) for k, v in sorted(globals().items()) if k.startswith("test_")]
    for name, fn in fns:
        fn()
        print(f"✓ {name}")
    print(f"\n{len(fns)} passed")
