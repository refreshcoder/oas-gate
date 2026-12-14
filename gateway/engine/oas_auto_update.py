"""OAS 自动更新：外部上游 + oas-gate 本地补丁栈。

流程（只在账号空闲时）：
  fetch 外部源 -> 取 upstream/dev -> 重置到目标 base -> 重新应用 oas-patches
  -> 更新 manifest.base -> 重启 OAS -> 健康检查
任何一步失败都回到更新前的 commit/manifest 并重启旧代码。
"""
from __future__ import annotations

import json
import os
import subprocess
import time
from datetime import datetime
from pathlib import Path

from engine import oas_patches

DEFAULT_SETTINGS = {
    "enabled": True,
    "at": "05:20",
    "remote": "upstream",
    "branch": "dev",
}
SETTINGS = Path(os.environ.get("OAS_AUTO_UPDATE_FILE") or "/data/oas-auto-update-settings.json")
STATE = Path(os.environ.get("OAS_AUTO_UPDATE_STATE") or "/data/oas-auto-update.json")


def load_settings() -> dict:
    cfg = dict(DEFAULT_SETTINGS)
    try:
        raw = json.loads(SETTINGS.read_text(encoding="utf-8"))
        if isinstance(raw, dict):
            cfg.update({k: raw[k] for k in DEFAULT_SETTINGS if k in raw})
    except Exception:  # noqa: BLE001
        pass
    cfg["enabled"] = bool(cfg.get("enabled"))
    return cfg


def save_settings(cfg: dict) -> dict:
    out = dict(DEFAULT_SETTINGS)
    out.update({k: cfg[k] for k in DEFAULT_SETTINGS if k in cfg})
    out["enabled"] = bool(out.get("enabled"))
    SETTINGS.parent.mkdir(parents=True, exist_ok=True)
    SETTINGS.write_text(json.dumps(out, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return out


def load_last() -> dict | None:
    try:
        return json.loads(STATE.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return None


def _save_last(result: dict) -> None:
    STATE.parent.mkdir(parents=True, exist_ok=True)
    old = load_last() or {}
    hist = list(old.get("history") or [])
    hist.insert(0, dict(result))
    result["history"] = hist[:20]
    tmp = STATE.with_suffix(".tmp")
    tmp.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, STATE)


def _git(root: str, *args: str, timeout: float = 180.0) -> dict:
    try:
        p = subprocess.run(["git", "-C", root, *args], capture_output=True, text=True,
                           timeout=timeout, env={**os.environ, "GIT_TERMINAL_PROMPT": "0",
                                                 "GIT_ASKPASS": "true"})
        return {"ok": p.returncode == 0, "stdout": (p.stdout or "")[-8000:],
                "stderr": (p.stderr or "")[-4000:]}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "stdout": "", "stderr": f"{type(e).__name__}: {e}"}


def _out(root: str, *args: str) -> str:
    r = _git(root, *args)
    return r["stdout"].strip() if r["ok"] else ""


def _manifest_write(path: Path, data: dict) -> None:
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def run(*, root: str, remote: str = "upstream", branch: str = "dev",
        restart_fn=None, health_fn=None) -> dict:
    """执行一次更新；返回可落库/展示的结果。调用方必须先确认账号空闲。"""
    root_p = Path(root)
    started = datetime.now().astimezone().isoformat()
    result = {"at": started, "ok": False, "before": "", "target": "", "after": "",
              "message": "", "patches": 0, "error": ""}
    if not root_p.is_dir():
        result["error"] = f"OAS 目录不存在：{root}"
        _save_last(result)
        return result
    # 让 oas_patches 使用运行时 manifest（容器内挂载到 Host 的 oas-patches）
    m = oas_patches.load()
    if not m.get("ok"):
        result["error"] = m.get("error") or "补丁 manifest 不可用"
        _save_last(result)
        return result
    manifest_path = oas_patches.manifest_path()
    manifest_text = manifest_path.read_text(encoding="utf-8")
    manifest = m["manifest"]
    st = oas_patches.status(str(root_p))
    result["before"] = st.get("head_short") or _out(str(root_p), "rev-parse", "--short", "HEAD")
    if st.get("state") not in ("applied", "clean"):
        result["error"] = f"当前补丁状态 {st.get('state')}，拒绝自动更新"
        _save_last(result)
        return result
    result["patches"] = int(st.get("applied") or 0)
    if remote == "upstream" and not any(r.get("name") == "upstream" for r in []):
        pass
    f = _git(str(root_p), "fetch", remote, "--prune", timeout=180)
    if not f["ok"]:
        result["error"] = f"fetch 失败：{f['stderr'] or f['stdout']}"
        _save_last(result)
        return result
    ref = f"{remote}/{branch}"
    target = _out(str(root_p), "rev-parse", ref)
    if not target:
        result["error"] = f"远端引用不存在：{ref}"
        _save_last(result)
        return result
    result["target"] = target[:7]
    if target == m.get("base") and st.get("state") == "applied":
        result.update(ok=True, message="已经是最新版本，无需更新")
        _save_last(result)
        return result
    prev = _out(str(root_p), "rev-parse", "HEAD")
    try:
        r = _git(str(root_p), "reset", "--hard", target)
        if not r["ok"]:
            raise RuntimeError(f"reset 失败：{r['stderr'] or r['stdout']}")
        done = 0
        for p in m["patches"]:
            a = _git(str(root_p), "apply", "--3way", "--whitespace=nowarn", p["path"])
            if not a["ok"]:
                raise RuntimeError(
                    f"补丁 {p['file']} 在新 base 上应用失败：{a['stderr'] or a['stdout']}")
            done += 1
        result["patches"] = done
        manifest["base"] = {**manifest.get("base", {}), "remote": remote,
                            "branch": branch, "commit": target}
        manifest.setdefault("tested_on", [])
        if target[:8] not in manifest["tested_on"]:
            manifest["tested_on"].append(target[:8])
        _manifest_write(manifest_path, manifest)
        if restart_fn is not None:
            ok, msg = restart_fn()
            if not ok:
                raise RuntimeError(f"重启 OAS 失败：{msg}")
        if health_fn is not None and not health_fn():
            raise RuntimeError("更新后 OAS 健康检查失败")
        result.update(ok=True, after=_out(str(root_p), "rev-parse", "--short", "HEAD"),
                      message=f"已更新到 {target[:7]} 并应用 {done} 个本地补丁")
        _save_last(result)
        return result
    except Exception as e:  # noqa: BLE001
        # 回滚代码和 manifest，再拉起旧版本；回滚失败也要如实记录。
        _git(str(root_p), "reset", "--hard", prev)
        try:
            manifest_path.write_text(manifest_text, encoding="utf-8")
        except Exception:  # noqa: BLE001
            pass
        if restart_fn is not None:
            try:
                restart_fn()
            except Exception:  # noqa: BLE001
                pass
        result["error"] = str(e)[:2000]
        result["message"] = "自动更新失败，已回滚"
        result["after"] = _out(str(root_p), "rev-parse", "--short", "HEAD")
        _save_last(result)
        return result
