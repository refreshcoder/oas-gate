"""OAS 外部补丁栈：manifest 加载、状态检测、按顺序应用。

补丁文件和 manifest 放在 oas-gate 仓库的 `oas-patches/`（镜像内
`/opt/oas-gate/oas-patches`），OAS 工作区不再保留本地提交。

状态含义：
- clean:          HEAD == manifest base，补丁未应用
- applied:        HEAD == base，所有补丁按顺序已应用
- partial:        HEAD == base，只应用了一部分（异常状态）
- unmanaged:      HEAD != base（例如仍停在 local-patches），不自动处理
- missing/error:  manifest 或补丁文件缺失
"""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
from pathlib import Path

DEFAULT_DIR = Path(__file__).resolve().parents[2] / "oas-patches"


def patches_dir() -> Path:
    return Path(os.environ.get("OAS_PATCHES_DIR") or DEFAULT_DIR)


def manifest_path() -> Path:
    return patches_dir() / "manifest.json"


def _git(root: str, *args: str, timeout: float = 30.0) -> dict:
    try:
        p = subprocess.run(
            ["git", "-C", root, *args], capture_output=True, text=True,
            timeout=timeout,
            env={**os.environ, "GIT_TERMINAL_PROMPT": "0", "GIT_ASKPASS": "true"},
        )
        return {"ok": p.returncode == 0, "code": p.returncode,
                "stdout": (p.stdout or "")[-8000:],
                "stderr": (p.stderr or "")[-4000:]}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "code": -1, "stdout": "", "stderr": f"{type(e).__name__}: {e}"}


def load() -> dict:
    """读取并做基本校验；返回 {ok, dir, manifest, error}。"""
    p = manifest_path()
    if not p.is_file():
        return {"ok": False, "dir": str(patches_dir()), "error": f"manifest 不存在：{p}"}
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "dir": str(patches_dir()), "error": f"manifest 解析失败：{e}"}
    if not isinstance(data, dict) or not isinstance(data.get("patches"), list):
        return {"ok": False, "dir": str(patches_dir()), "error": "manifest 缺少 patches 数组"}
    base = ((data.get("base") or {}).get("commit") or "").strip()
    if not base:
        return {"ok": False, "dir": str(patches_dir()), "error": "manifest 缺少 base.commit"}
    patches = []
    for i, item in enumerate(data["patches"]):
        if not isinstance(item, dict) or not item.get("file"):
            return {"ok": False, "dir": str(patches_dir()),
                    "error": f"manifest.patches[{i}] 缺少 file"}
        name = str(item["file"])
        if Path(name).is_absolute() or ".." in Path(name).parts:
            return {"ok": False, "dir": str(patches_dir()), "error": f"非法补丁路径：{name}"}
        fp = patches_dir() / name
        if not fp.is_file():
            return {"ok": False, "dir": str(patches_dir()), "error": f"补丁不存在：{name}"}
        want = str(item.get("sha256") or "")
        if want:
            got = hashlib.sha256(fp.read_bytes()).hexdigest()
            if got != want:
                return {"ok": False, "dir": str(patches_dir()),
                        "error": f"补丁哈希不匹配：{name}"}
        patches.append({**item, "path": str(fp)})
    return {"ok": True, "dir": str(patches_dir()), "manifest": {**data, "patches": patches},
            "base": base, "patches": patches, "error": ""}


def _head(root: str) -> str:
    r = _git(root, "rev-parse", "HEAD")
    return r["stdout"].strip() if r["ok"] else ""


def _reverse_check(root: str, patch: dict) -> bool:
    # 已应用的补丁可以反向 dry-run；未应用/部分冲突时返回 False。
    r = _git(root, "apply", "--reverse", "--check", "--whitespace=nowarn", patch["path"])
    return bool(r["ok"])


def _marker_check(root: str, patch: dict) -> bool | None:
    """用 manifest 的 markers 判断补丁是否已应用。

    多个补丁改同一文件时，逐个 reverse --check 会受后续补丁影响，
    例如 script.py 上 0002/0003/0004 互相覆盖上下文；markers 更可靠。
    """
    markers = [str(x) for x in (patch.get("markers") or []) if str(x)]
    if not markers:
        return None
    for path in patch.get("touches") or []:
        try:
            text = (Path(root) / str(path)).read_text(encoding="utf-8")
        except Exception:  # noqa: BLE001
            continue
        if all(m in text for m in markers):
            return True
    return False


def _validate_touches(m: dict) -> str:
    for p in m["patches"]:
        for path in p.get("touches") or []:
            s = str(path).replace("\\", "/")
            if s.startswith("/") or ".." in Path(s).parts:
                return f"补丁 {p['file']} 包含非法路径：{path}"
            if s == "config" or s.startswith("config/") or s.startswith("log/") or s == ".git":
                return f"补丁 {p['file']} 不允许修改数据目录：{path}"
    return ""


def status(root: str) -> dict:
    m = load()
    if not m["ok"]:
        return {"ok": False, "state": "missing", "error": m["error"],
                "dir": m.get("dir", ""), "base": "", "head": "", "total": 0,
                "applied": 0, "patches": []}
    if not Path(root).is_dir():
        return {"ok": False, "state": "error", "error": f"OAS 目录不存在：{root}",
                "dir": m["dir"], "base": m["base"], "head": "", "total": len(m["patches"]),
                "applied": 0, "patches": []}
    err = _validate_touches(m)
    if err:
        return {"ok": False, "state": "error", "error": err, "dir": m["dir"],
                "base": m["base"], "head": "", "total": len(m["patches"]),
                "applied": 0, "patches": []}
    head = _head(root)
    total = len(m["patches"])
    patch_info = [{"file": p["file"], "description": p.get("description", ""),
                   "applied": False} for p in m["patches"]]
    if not head:
        return {"ok": False, "state": "error", "error": "读不到 OAS HEAD",
                "dir": m["dir"], "base": m["base"], "head": "", "total": total,
                "applied": 0, "patches": patch_info}
    if head != m["base"]:
        return {"ok": True, "state": "unmanaged", "dir": m["dir"],
                "base": m["base"], "head": head, "head_short": head[:7],
                "total": total, "applied": 0, "patches": patch_info,
                "error": "当前 OAS HEAD 不是 manifest base；补丁集未启用"}
    # 逐个反向检查，判断已应用数量
    flags = []
    for p in m["patches"]:
        marked = _marker_check(root, p)
        flags.append(_reverse_check(root, p) if marked is None else marked)
    applied_flags = flags
    for info, flag in zip(patch_info, applied_flags):
        info["applied"] = bool(flag)
    count = sum(1 for x in applied_flags if x)
    if count == total:
        state = "applied"
    elif count == 0:
        state = "clean"
    else:
        state = "partial"
    return {"ok": True, "state": state, "dir": m["dir"], "base": m["base"],
            "head": head, "head_short": head[:7], "total": total, "applied": count,
            "patches": patch_info, "error": ""}


def apply(root: str) -> dict:
    """从 manifest base 开始按顺序应用全部补丁；失败时 reverse 已应用的部分。"""
    st = status(root)
    if not st.get("ok"):
        return st
    if st["state"] == "applied":
        return {**st, "ok": True, "message": "补丁已全部应用"}
    if st["state"] != "clean":
        return {**st, "ok": False,
                "error": f"当前状态 {st['state']}，只允许从 base clean 状态应用"}
    m = load()
    if not m["ok"]:
        return {**st, "ok": False, "error": m["error"]}
    done: list[dict] = []
    for p in m["patches"]:
        r = _git(root, "apply", "--3way", "--whitespace=nowarn", p["path"])
        if not r["ok"]:
            for prev in reversed(done):
                _git(root, "apply", "--reverse", "--whitespace=nowarn", prev["path"])
            return {**st, "ok": False, "state": "error",
                    "error": f"补丁 {Path(p['path']).name} 应用失败："
                             f"{r['stderr'] or r['stdout'] or 'unknown'}",
                    "failed_patch": p["file"]}
        done.append(p)
    return {**status(root), "ok": True, "message": f"已应用 {len(done)} 个补丁"}
