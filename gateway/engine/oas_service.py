"""OAS 服务托管：状态 / 启停 / 仓库与分支切换 / 更新。

原则：
- 代码源以**线上目录**为准（默认 /mnt/disk1/.../OnmyojiAutoScript），不是 vendor/oas；
- 只有「所有账号空闲」时才允许重启/更新，避免把跑到一半的任务杀掉；
- 更新只做 **fast-forward**：分叉就让用户自己合并，绝不自动 reset 掉本地补丁；
- 所有写操作都要访问 token（网关默认 0.0.0.0，无鉴权）。
"""
from __future__ import annotations

import json
import os
import re
import secrets
import subprocess
import time
from pathlib import Path

from engine import oas_patches

DEFAULTS = {
    "path": "/mnt/disk1/appdata/yys-unraid-redroid/OnmyojiAutoScript",
    "container": "oas",
    "remote": "upstream",
    "branch": "dev",       # 空 = 当前分支
    "token": "",
    "history": [],         # 最近切换/更新的版本（最多 20 条）
}

SAFE_NAME = re.compile(r"^[A-Za-z0-9._/-]+$")


def settings_path() -> Path:
    p = os.environ.get("OAS_SERVICE_FILE")
    if p:
        return Path(p)
    return Path(__file__).resolve().parents[1] / "oas-service.json"


def _new_token() -> str:
    return secrets.token_urlsafe(24)


def load() -> dict:
    p = settings_path()
    cfg = dict(DEFAULTS)
    try:
        raw = json.loads(p.read_text(encoding="utf-8"))
        if isinstance(raw, dict):
            cfg.update({k: raw[k] for k in DEFAULTS if k in raw})
    except Exception:  # noqa: BLE001
        pass
    # 环境变量优先（部署时可以用它固定 token）
    cfg["token"] = os.environ.get("OAS_SERVICE_TOKEN") or cfg.get("token") or ""
    if not cfg["token"]:
        cfg["token"] = _new_token()
        save(cfg)
    if not cfg.get("path") or not Path(cfg["path"]).is_dir():
        cfg["path"] = str(os.environ.get("OAS_ROOT") or DEFAULTS["path"])
    cfg["container"] = os.environ.get("OAS_CONTAINER") or cfg.get("container") or "oas"
    return cfg


def save(cfg: dict) -> dict:
    p = settings_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(p.suffix + ".tmp")
    data = json.dumps(cfg, ensure_ascii=False, indent=2)
    tmp.write_text(data, encoding="utf-8")
    try:
        os.replace(tmp, p)
    except OSError:
        # 单文件 bind mount 无法 rename（EXDEV），退化为直接覆盖。
        p.write_text(data, encoding="utf-8")
        try:
            tmp.unlink()
        except OSError:
            pass
    try:
        os.chmod(p, 0o600)
    except OSError:
        pass
    return cfg


def _run(args: list[str], cwd: str | None = None, timeout: float = 30.0) -> dict:
    try:
        p = subprocess.run(args, cwd=cwd, capture_output=True, text=True,
                           timeout=timeout, env={**os.environ, "GIT_TERMINAL_PROMPT": "0",
                                                 "GIT_ASKPASS": "true"})
        return {"ok": p.returncode == 0, "code": p.returncode,
                "stdout": (p.stdout or "")[-8000:], "stderr": (p.stderr or "")[-4000:]}
    except subprocess.TimeoutExpired:
        return {"ok": False, "code": -1, "stdout": "", "stderr": f"超时（{timeout}s）"}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "code": -1, "stdout": "", "stderr": f"{type(e).__name__}: {e}"}


def _git(cfg: dict, *args: str, timeout: float = 30.0) -> dict:
    return _run(["git", "-C", cfg["path"], *args], timeout=timeout)


def _git_out(cfg: dict, *args: str) -> str:
    r = _git(cfg, *args)
    return r["stdout"].strip() if r["ok"] else ""


def _valid_name(value: str, what: str) -> str:
    value = (value or "").strip()
    if not value or not SAFE_NAME.match(value) or value.startswith("-"):
        raise ValueError(f"{what} 非法：{value!r}")
    return value


def repo_state(cfg: dict) -> dict:
    path = cfg["path"]
    if not Path(path).is_dir():
        return {"ok": False, "error": f"目录不存在：{path}"}
    dirty = _git_out(cfg, "status", "--porcelain", "-uno")
    branch = _git_out(cfg, "rev-parse", "--abbrev-ref", "HEAD")
    head = _git_out(cfg, "rev-parse", "--short", "HEAD")
    subject = _git_out(cfg, "log", "-1", "--pretty=%s")
    remotes = []
    for line in _git_out(cfg, "remote", "-v").splitlines():
        parts = line.split()
        if len(parts) >= 3 and parts[2] == "(fetch)":
            remotes.append({"name": parts[0], "url": parts[1]})
    try:
        patch_state = oas_patches.status(path)
    except Exception as e:  # noqa: BLE001 - 补丁状态不能拖垮仓库状态
        patch_state = {"ok": False, "state": "error", "error": f"{type(e).__name__}: {e}",
                       "base": "", "head": "", "total": 0, "applied": 0, "patches": []}
    return {
        "ok": True, "path": path, "branch": branch, "head": head, "subject": subject,
        "dirty": bool(dirty), "dirty_files": dirty.splitlines()[:20],
        "remotes": remotes, "patches": patch_state,
    }


def patches(cfg: dict) -> dict:
    """只读补丁状态；写操作走 apply_patches。"""
    return oas_patches.status(cfg["path"])


def apply_patches(cfg: dict, *, restart: bool, server_url: str | None,
                  idle: bool, force: bool = False, restart_fn=None) -> dict:
    """从 manifest base clean 状态应用补丁；失败/重启失败回滚工作区。"""
    if not idle and not force:
        return {"ok": False, "error": "账号正在运行任务，拒绝应用补丁（可先停任务或强制）"}
    st = oas_patches.status(cfg["path"])
    if not st.get("ok"):
        return st
    if st.get("state") == "applied":
        return {**st, "ok": True, "message": "补丁已全部应用"}
    if st.get("state") != "clean":
        return {**st, "ok": False,
                "error": f"当前补丁状态为 {st.get('state')}，只允许从 base clean 状态应用"}
    prev = _git_out(cfg, "rev-parse", "HEAD")
    applied = oas_patches.apply(cfg["path"])
    if not applied.get("ok"):
        return applied
    if not restart:
        _remember(cfg, {"action": "patches", "commit": prev[:7], "applied": applied.get("applied")})
        return {**applied, "restarted": False}
    if restart_fn is not None:
        ok, msg = restart_fn()
        d = {"ok": ok, "error": "" if ok else msg}
    else:
        d = docker_action(cfg, "restart")
    if not d["ok"]:
        _git(cfg, "reset", "--hard", prev)
        return {"ok": False, "error": f"重启失败：{d['error']}，已回滚补丁"}
    if not oas_healthy(server_url):
        _git(cfg, "reset", "--hard", prev)
        if restart_fn is not None:
            restart_fn()
        else:
            docker_action(cfg, "restart")
        return {"ok": False, "error": "补丁应用后 OAS 健康检查失败，已回滚"}
    _remember(cfg, {"action": "patches", "commit": prev[:7], "applied": applied.get("applied")})
    return {**applied, "restarted": True}


def reset_patches(cfg: dict, *, restart: bool, server_url: str | None,
                  idle: bool, force: bool = False, restart_fn=None) -> dict:
    """移除已应用补丁，回到 manifest base；用于切版本/重新验证。"""
    if not idle and not force:
        return {"ok": False, "error": "账号正在运行任务，拒绝移除补丁（可先停任务或强制）"}
    st = oas_patches.status(cfg["path"])
    if not st.get("ok"):
        return st
    if st.get("state") not in ("applied", "partial"):
        return {**st, "ok": False, "error": f"当前补丁状态为 {st.get('state')}，无需移除"}
    prev = _git_out(cfg, "rev-parse", "HEAD")
    r = _git(cfg, "reset", "--hard", "HEAD")
    if not r["ok"]:
        return {"ok": False, "error": r["stderr"] or "reset 失败"}
    if not restart:
        _remember(cfg, {"action": "patches-reset", "commit": prev[:7]})
        return {**oas_patches.status(cfg["path"]), "restarted": False}
    if restart_fn is not None:
        ok, msg = restart_fn()
        d = {"ok": ok, "error": "" if ok else msg}
    else:
        d = docker_action(cfg, "restart")
    if not d["ok"]:
        oas_patches.apply(cfg["path"])
        return {"ok": False, "error": f"重启失败：{d['error']}，已恢复补丁"}
    if not oas_healthy(server_url):
        # 回到 base 后健康失败：恢复补丁并重启，避免半状态
        oas_patches.apply(cfg["path"])
        if restart_fn is not None:
            restart_fn()
        else:
            docker_action(cfg, "restart")
        return {"ok": False, "error": "移除补丁后 OAS 健康检查失败，已恢复补丁并重启"}
    _remember(cfg, {"action": "patches-reset", "commit": prev[:7]})
    return {**oas_patches.status(cfg["path"]), "restarted": True}


def branches(cfg: dict) -> dict:
    r = _git(cfg, "branch", "-a", "--format=%(refname:short)")
    if not r["ok"]:
        return {"ok": False, "error": r["stderr"] or "读取分支失败", "branches": []}
    names = []
    for line in r["stdout"].splitlines():
        name = line.strip()
        if not name or name.endswith("/HEAD"):
            continue
        names.append(name)
    return {"ok": True, "branches": sorted(set(names)),
            "current": _git_out(cfg, "rev-parse", "--abbrev-ref", "HEAD")}


def fetch(cfg: dict, remote: str) -> dict:
    remote = _valid_name(remote, "remote")
    r = _git(cfg, "fetch", remote, "--prune", timeout=180)
    return {"ok": r["ok"], "remote": remote,
            "stdout": r["stdout"][-2000:], "error": "" if r["ok"] else (r["stderr"] or "fetch 失败")}


def checkout(cfg: dict, branch: str) -> dict:
    branch = _valid_name(branch, "branch")
    state = repo_state(cfg)
    if state.get("dirty"):
        return {"ok": False, "error": "工作区有未提交改动，先处理再切换分支"}
    r = _git(cfg, "checkout", branch, timeout=60)
    return {"ok": r["ok"], "branch": branch,
            "error": "" if r["ok"] else (r["stderr"] or "checkout 失败")}


def set_remote_url(cfg: dict, remote: str, url: str) -> dict:
    remote = _valid_name(remote, "remote")
    url = (url or "").strip()
    if not re.match(r"^(https?://|git@|ssh://)", url):
        return {"ok": False, "error": "remote 地址必须是 http(s)://、ssh:// 或 git@"}
    r = _git(cfg, "remote", "set-url", remote, url)
    if not r["ok"]:
        r2 = _git(cfg, "remote", "add", remote, url)
        if not r2["ok"]:
            return {"ok": False, "error": r2["stderr"] or "设置 remote 失败"}
    cfg["remote"] = remote
    save(cfg)
    return {"ok": True, "remote": remote, "url": url}


def pull_ff(cfg: dict, remote: str, branch: str) -> dict:
    """只做 fast-forward；分叉/本地改动一律拒绝。"""
    remote = _valid_name(remote, "remote")
    branch = _valid_name(branch, "branch")
    state = repo_state(cfg)
    if state.get("dirty"):
        return {"ok": False, "error": "工作区有未提交改动，拒绝更新"}
    f = fetch(cfg, remote)
    if not f["ok"]:
        return f
    target = f"{remote}/{branch}"
    r = _git(cfg, "merge", "--ff-only", target, timeout=120)
    if not r["ok"]:
        return {"ok": False, "error": f"无法快进到 {target}（可能已分叉，需要人工合并）",
                "stdout": r["stdout"], "stderr": r["stderr"]}
    return {"ok": True, "branch": branch, "head": _git_out(cfg, "rev-parse", "--short", "HEAD"),
            "subject": _git_out(cfg, "log", "-1", "--pretty=%s")}


def _remember(cfg: dict, entry: dict) -> None:
    hist = list(cfg.get("history") or [])
    hist.insert(0, {"at": time.strftime("%Y-%m-%dT%H:%M:%S%z"), **entry})
    cfg["history"] = hist[:20]
    save(cfg)


def _log_lines(cfg: dict, ref: str, limit: int = 20) -> list[dict]:
    r = _git(cfg, "log", ref, f"-n{max(1, min(limit, 100))}",
             "--pretty=%h|%cs|%s")
    out = []
    if not r["ok"]:
        return out
    for line in r["stdout"].splitlines():
        parts = line.split("|", 2)
        if len(parts) == 3:
            out.append({"ref": parts[0], "date": parts[1], "subject": parts[2]})
    return out


def tags(cfg: dict, limit: int = 40) -> list[dict]:
    r = _git(cfg, "for-each-ref", "--sort=-creatordate",
             "--format=%(refname:short)|%(objectname:short)|%(creatordate:short)|%(subject)",
             "refs/tags")
    out = []
    if not r["ok"]:
        return out
    for line in r["stdout"].splitlines()[:max(1, limit)]:
        parts = line.split("|", 3)
        if len(parts) == 4:
            out.append({"ref": parts[0], "commit": parts[1], "date": parts[2], "subject": parts[3]})
    return out


def versions(cfg: dict, remote: str = "origin", branch: str = "", *,
             fetch_first: bool = False, limit: int = 20) -> dict:
    """版本总览：当前 HEAD、远端最新、领先/落后、最近 tag 与提交、切换历史。"""
    state = repo_state(cfg)
    if not state.get("ok"):
        return state
    remote = _valid_name(remote, "remote")
    if fetch_first:
        f = fetch(cfg, remote)
        if not f["ok"]:
            return f
    cur_ref = state.get("branch") or ""
    # detached HEAD 时 branch=HEAD，退回调用方给的分支
    target_branch = branch or (cur_ref if cur_ref and cur_ref != "HEAD" else "")
    target_branch = _valid_name(target_branch, "branch") if target_branch else ""
    remote_ref = f"{remote}/{target_branch}" if target_branch else ""
    ahead = behind = 0
    remote_head = ""
    remote_subject = ""
    remote_commit = ""
    if remote_ref:
        verify = _git(cfg, "rev-parse", "--verify", "--quiet", f"{remote_ref}^{{commit}}")
        if not verify["ok"]:
            return {"ok": False, "error": f"远端引用不存在：{remote_ref}（先 fetch）"}
        remote_commit = verify["stdout"].strip()
        remote_head = _git_out(cfg, "rev-parse", "--short", remote_ref)
        remote_subject = _git_out(cfg, "log", "-1", "--pretty=%s", remote_ref)
        counts = _git_out(cfg, "rev-list", "--left-right", "--count", f"HEAD...{remote_ref}")
        parts = counts.split()
        if len(parts) == 2:
            ahead, behind = int(parts[0]), int(parts[1])
    return {
        "ok": True,
        "current": {
            "branch": cur_ref, "head": state.get("head"),
            "subject": state.get("subject"), "dirty": state.get("dirty"),
            "ref": _git_out(cfg, "rev-parse", "HEAD"),
        },
        "remote": {
            "name": remote, "branch": target_branch, "ref": remote_ref,
            "head": remote_head, "commit": remote_commit, "subject": remote_subject,
            "ahead": ahead, "behind": behind,
        },
        "patches": oas_patches.status(cfg["path"]),
        "tags": tags(cfg, limit),
        "commits": _log_lines(cfg, remote_ref or "HEAD", limit),
        "history": list(cfg.get("history") or [])[:20],
    }


def checkout_version(cfg: dict, ref: str, *, restart: bool, server_url: str | None,
                     idle: bool, force: bool = False, restart_fn=None,
                     use_patches: bool = False) -> dict:
    """切到指定 tag/commit/分支；失败回滚到切换前的引用并重启。"""
    if not idle and not force:
        return {"ok": False, "error": "账号正在运行任务，拒绝切换版本（可先停任务或强制）"}
    ref = _valid_name(ref, "ref")
    state = repo_state(cfg)
    if not state.get("ok"):
        return state
    if state.get("dirty"):
        return {"ok": False, "error": "工作区有未提交改动，先处理再切换版本"}
    verify = _git(cfg, "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}")
    if not verify["ok"]:
        return {"ok": False, "error": f"引用不存在：{ref}（先 fetch / 刷新版本）"}
    target = verify["stdout"].strip()
    if use_patches:
        m = oas_patches.load()
        if not m.get("ok"):
            return {"ok": False, "error": m.get("error") or "补丁 manifest 不可用"}
        if target != m["base"]:
            return {"ok": False, "error": f"目标 {ref} 不是 manifest base，拒绝带补丁切换"}
    prev = _git_out(cfg, "rev-parse", "HEAD")
    prev_branch = state.get("branch") or ""
    is_branch = _git(cfg, "show-ref", "--verify", "--quiet", f"refs/heads/{ref}")["ok"]
    checkout_args = ("checkout", ref) if is_branch else ("checkout", "--detach", ref)
    r = _git(cfg, *checkout_args, timeout=60)
    if not r["ok"]:
        return {"ok": False, "error": r["stderr"] or "checkout 失败"}
    switched = {"head": _git_out(cfg, "rev-parse", "--short", "HEAD"),
                "subject": _git_out(cfg, "log", "-1", "--pretty=%s"),
                "branch": _git_out(cfg, "rev-parse", "--abbrev-ref", "HEAD"),
                "detached": not is_branch}
    def rollback() -> None:
        # 补丁应用在工作区里；先清掉再切回原引用。
        _git(cfg, "reset", "--hard", "HEAD")
        if prev_branch and prev_branch != "HEAD":
            _git(cfg, "checkout", prev_branch)
        else:
            _git(cfg, "checkout", "--detach", prev)

    if use_patches:
        applied = oas_patches.apply(cfg["path"])
        if not applied.get("ok"):
            rollback()
            return {"ok": False, "error": f"补丁应用失败，已回滚：{applied.get('error', '')}",
                    "patches": applied}
        switched["patches"] = applied

    if not restart:
        _remember(cfg, {"action": "switch", "ref": ref, "commit": switched["head"],
                        "subject": switched["subject"], "detached": switched["detached"]})
        return {"ok": True, "switched": switched, "restarted": False}

    if restart_fn is not None:
        ok, msg = restart_fn()
        d = {"ok": ok, "error": "" if ok else msg}
    else:
        d = docker_action(cfg, "restart")
    if not d["ok"]:
        rollback()
        return {"ok": False, "error": f"重启失败：{d['error']}，已回滚到 {prev[:7]}"}
    if not oas_healthy(server_url):
        rollback()
        if restart_fn is not None:
            restart_fn()
        else:
            docker_action(cfg, "restart")
        return {"ok": False, "error": "切换后 OAS 健康检查失败，已回滚并重启"}
    _remember(cfg, {"action": "switch", "ref": ref, "commit": switched["head"],
                    "subject": switched["subject"], "detached": switched["detached"]})
    return {"ok": True, "switched": switched, "restarted": True,
            "head_before": prev[:7], "rolled_back": False}


def container_state(cfg: dict) -> dict:
    name = cfg["container"]
    r = _run(["docker", "inspect", name, "--format",
              "{{.State.Status}}|{{.State.StartedAt}}|{{.Config.Image}}|{{.Image}}"])
    if not r["ok"]:
        return {"running": False, "status": "missing", "error": r["stderr"][-300:]}
    parts = (r["stdout"].strip() or "|||").split("|")
    status = parts[0] if len(parts) > 0 else "unknown"
    return {
        "running": status == "running", "status": status,
        "started_at": parts[1] if len(parts) > 1 else "",
        "image": parts[2] if len(parts) > 2 else "",
        "image_id": (parts[3][:19] if len(parts) > 3 else ""),
    }


def docker_action(cfg: dict, action: str) -> dict:
    if action not in ("start", "stop", "restart"):
        raise ValueError("action 只能是 start/stop/restart")
    r = _run(["docker", action, cfg["container"]], timeout=120)
    return {"ok": r["ok"], "action": action,
            "error": "" if r["ok"] else (r["stderr"] or "docker 操作失败")}


def logs(cfg: dict, tail: int = 120) -> dict:
    tail = max(1, min(int(tail or 120), 2000))
    r = _run(["docker", "logs", "--tail", str(tail), cfg["container"]], timeout=30)
    return {"ok": r["ok"], "lines": (r["stdout"] or "").splitlines()[-tail:],
            "error": "" if r["ok"] else r["stderr"]}


def oas_healthy(server_url: str | None, timeout: float = 60.0) -> bool:
    """重启后等 OAS 端口可连接。

    OAS server 的 HTTP 路由会随版本变化，部分版本对 /script/test 也返回 404；
    HTTP 状态码不能代表进程是否起来，改用 TCP 探活。
    """
    if not server_url:
        return True
    import socket
    from urllib.parse import urlsplit
    u = urlsplit(server_url)
    host = u.hostname or "127.0.0.1"
    port = u.port or (443 if u.scheme == "https" else 80)
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            with socket.create_connection((host, port), timeout=3):
                return True
        except OSError:
            pass
        time.sleep(2)
    return False


def _update_patches(cfg: dict, remote: str, branch: str, *, restart: bool,
                   server_url: str | None, idle: bool, force: bool,
                   restart_fn=None) -> dict:
    """补丁模式更新：只允许更新到 manifest.base，reset 后重新应用补丁。"""
    if not idle and not force:
        return {"ok": False, "error": "账号正在运行任务，拒绝重启 OAS（可先停任务或强制）"}
    m = oas_patches.load()
    if not m.get("ok"):
        return {"ok": False, "error": m.get("error") or "补丁 manifest 不可用"}
    st = oas_patches.status(cfg["path"])
    if not st.get("ok"):
        return st
    if st.get("state") not in ("clean", "applied"):
        return {"ok": False, "state": st.get("state"),
                "error": "当前工作区不在 manifest base（如仍是 local-patches），先切到 base 再更新"}
    branch = branch or (m.get("manifest", {}).get("base", {}) or {}).get("branch") or ""
    if not branch:
        return {"ok": False, "error": "补丁模式更新需要 branch（manifest 未提供 base.branch）"}
    f = fetch(cfg, remote)
    if not f["ok"]:
        return f
    target_ref = f"{remote}/{branch}"
    verify = _git(cfg, "rev-parse", "--verify", "--quiet", f"{target_ref}^{{commit}}")
    if not verify["ok"]:
        return {"ok": False, "error": f"远端引用不存在：{target_ref}（先 fetch）"}
    target = verify["stdout"].strip()
    if target != m["base"]:
        return {"ok": False, "error": f"远端 {target_ref} 不是 manifest base {m['base'][:7]}，"
                                     "拒绝自动更新；先更新补丁 manifest 并验证"}
    prev = _git_out(cfg, "rev-parse", "HEAD")
    prev_applied = st.get("state") == "applied"
    _git(cfg, "reset", "--hard", target)
    applied = oas_patches.apply(cfg["path"])
    if not applied.get("ok"):
        _git(cfg, "reset", "--hard", prev)
        if prev_applied:
            oas_patches.apply(cfg["path"])
        return {"ok": False, "error": f"补丁应用失败，已回滚：{applied.get('error', '')}",
                "patches": applied}
    if not restart:
        _remember(cfg, {"action": "update", "ref": branch, "commit": applied.get("head_short"),
                        "subject": "patched base"})
        return {"ok": True, "head": applied.get("head_short"), "subject": "patched base",
                "restarted": False, "patches": applied}
    if restart_fn is not None:
        ok, msg = restart_fn()
        d = {"ok": ok, "error": "" if ok else msg}
    else:
        d = docker_action(cfg, "restart")
    if not d["ok"]:
        _git(cfg, "reset", "--hard", prev)
        if prev_applied:
            oas_patches.apply(cfg["path"])
        return {"ok": False, "error": f"重启失败：{d['error']}，已回滚代码"}
    if not oas_healthy(server_url):
        _git(cfg, "reset", "--hard", prev)
        if prev_applied:
            oas_patches.apply(cfg["path"])
        if restart_fn is not None:
            restart_fn()
        else:
            docker_action(cfg, "restart")
        return {"ok": False, "error": "重启后健康检查失败，已回滚到更新前 commit 并重启"}
    _remember(cfg, {"action": "update", "ref": branch, "commit": applied.get("head_short"),
                    "subject": "patched base"})
    return {"ok": True, "head": applied.get("head_short"), "subject": "patched base",
            "restarted": True, "patches": applied, "head_before": prev[:7],
            "head_after": applied.get("head_short")}


def update(cfg: dict, remote: str, branch: str, *, restart: bool, server_url: str | None,
           idle: bool, force: bool = False, restart_fn=None,
           use_patches: bool = False) -> dict:
    if use_patches:
        return _update_patches(cfg, remote, branch, restart=restart, server_url=server_url,
                               idle=idle, force=force, restart_fn=restart_fn)
    if not idle and not force:
        return {"ok": False, "error": "账号正在运行任务，拒绝重启 OAS（可先停任务或强制）"}
    before = repo_state(cfg)
    if not before.get("ok"):
        return before
    if before.get("branch") == "HEAD":
        return {"ok": False, "error": "当前处于 detached HEAD（版本切换后），先切回分支再更新"}
    prev = _git_out(cfg, "rev-parse", "HEAD")
    p = pull_ff(cfg, remote, branch)
    if not p["ok"]:
        return p
    patch_result = None
    if not restart:
        _remember(cfg, {"action": "update", "ref": branch, "commit": p.get("head"),
                        "subject": p.get("subject"), "detached": False})
        return {"ok": True, **p, "restarted": False, "patches": patch_result}
    if restart_fn is not None:
        ok, msg = restart_fn()
        d = {"ok": ok, "error": "" if ok else msg}
    else:
        d = docker_action(cfg, "restart")
    if not d["ok"]:
        _git(cfg, "reset", "--hard", prev)
        return {"ok": False, "error": f"重启失败：{d['error']}，已回滚代码"}
    healthy = oas_healthy(server_url)
    if not healthy:
        _git(cfg, "reset", "--hard", prev)
        if restart_fn is not None:
            restart_fn()
        else:
            docker_action(cfg, "restart")
        return {"ok": False, "error": "重启后健康检查失败，已回滚到更新前 commit 并重启"}
    _remember(cfg, {"action": "update", "ref": branch, "commit": p.get("head"),
                    "subject": p.get("subject"), "detached": False})
    return {"ok": True, **p, "restarted": True, "rolled_back": False,
            "head_before": prev[:7], "head_after": p.get("head"),
            "patches": patch_result}
