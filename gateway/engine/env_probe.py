"""运行时环境探测：告诉前端「这台机器上哪些能力真的可用」。

## 为什么需要

界面上的按钮分两类：
1. **只读**（看事件、看历史、看配置）—— 永远可用
2. **写操作**（开始/暂停/重连/改配置）—— 依赖宿主环境

之前这些一律渲染，点了才失败。最典型的是 Docker 场景：
OAS 在容器里、gateway 在宿主，宿主 `python3` 跑不了 OAS，
点「开始」只会得到 `进程启动后退出（code 1）`。

用户要求：「检查环境并隐藏对应按钮」。所以这里做**真实探测**，
而不是猜——探测不到就不显示，而不是显示了再报错。

## 探测项

| 能力 | 判定 | 不可用的后果 |
|---|---|---|
| `process` | 能用 OAS_PYTHON 起 `oas_runner.py` 并 import 到 OAS 依赖 | 开始/暂停/重连/重启 全部隐藏 |
| `config_write` | OAS_ROOT 下有 config 目录且可写 | 配置页只读 |
| `config_hotload` | 配上 OAS_SERVER_URL 且能连通 | 改配置需重启才生效（仍可写，但提示） |
| `screenshot` | 有 OAS_ROOT（能映射截图路径） | 隐藏「看截图」 |
| `accounts_create` | config 目录可写 | 隐藏向导的「开始」 |
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path

# 探测结果缓存：环境不会在进程运行期间变化，探一次就够。
# 但**不要**缓存失败结果给用户看死——提供 refresh 用。
_cache: dict | None = None

# 起 OAS 需要能 import 这些
_OAS_NEEDED = ("rich", "cv2", "pydantic")


@dataclass
class Probe:
    process: bool = False
    process_reason: str = ""
    config_write: bool = False
    config_write_reason: str = ""
    config_hotload: bool = False
    config_hotload_reason: str = ""
    screenshot: bool = False
    screenshot_reason: str = ""
    accounts_create: bool = False
    accounts_create_reason: str = ""

    def capabilities(self) -> list[str]:
        out = []
        if self.process:
            out.append("process")
        if self.config_write:
            out.append("config_write")
        if self.config_hotload:
            out.append("config_hotload")
        if self.screenshot:
            out.append("screenshot")
        if self.accounts_create:
            out.append("accounts_create")
        return out

    def to_dict(self) -> dict:
        return {
            "capabilities": self.capabilities(),
            "checks": {
                "process": {"ok": self.process, "reason": self.process_reason},
                "config_write": {"ok": self.config_write, "reason": self.config_write_reason},
                "config_hotload": {"ok": self.config_hotload, "reason": self.config_hotload_reason},
                "screenshot": {"ok": self.screenshot, "reason": self.screenshot_reason},
                "accounts_create": {"ok": self.accounts_create, "reason": self.accounts_create_reason},
            },
        }


def _resolve_python(python: str) -> str:
    """把解释器路径规范化。

    `subprocess` 用 cwd=oas_root，相对路径会相对 OAS 目录解析——
    用户写的 `./venv/bin/python` 本意是相对当前工作目录，容易误报"不存在"。
    """
    if os.sep in python or (os.altsep and os.altsep in python):
        return str(Path(python).expanduser().resolve())
    found = shutil.which(python)
    return found or python


def _check_python_has_oas(python: str, oas_root: Path, timeout: float = 8.0) -> tuple[bool, str]:
    """在目标解释器里试 import OAS 必需依赖。

    这是唯一可靠的判定：即使 `python --version` 是 3.10，没装依赖也跑不起来。
    """
    code = (
        "import importlib.util\n"
        f"missing=[m for m in {list(_OAS_NEEDED)!r} if importlib.util.find_spec(m) is None]\n"
        "print('OK' if not missing else 'MISSING:'+','.join(missing))\n"
    )
    shown = python                     # 报错用用户原样写法的路径，便于对照
    python = _resolve_python(python)
    try:
        r = subprocess.run([python, "-c", code], cwd=str(oas_root),
                           capture_output=True, text=True, timeout=timeout)
    except FileNotFoundError:
        return False, f"解释器不存在：{python}"
    except subprocess.TimeoutExpired:
        return False, f"探测超时（{timeout:.0f}s）"
    except Exception as e:  # noqa: BLE001
        return False, f"探测失败：{e}"
    out = (r.stdout or "").strip().splitlines()
    last = out[-1] if out else ""
    if last == "OK":
        return True, ""
    if last.startswith("MISSING:"):
        return False, f"{shown} 缺少 OAS 依赖：{last[8:]}（pip install -r requirements.txt）"
    err = (r.stderr or "").strip().splitlines()
    return False, f"{shown} 无法加载 OAS：{err[-1] if err else last or r.returncode}"


def probe(oas_root: str | None, oas_python: str, oas_server: str,
          event_root: str | None, *, refresh: bool = False) -> dict:
    """返回 {capabilities:[...], checks:{...}}。结果缓存。"""
    global _cache
    if _cache is not None and not refresh:
        return _cache

    p = Probe()

    # ── 1. 进程管理 ──
    if not oas_root:
        p.process_reason = "未设置 OAS_ROOT"
    else:
        root = Path(oas_root)
        if not (root / "script.py").exists():
            p.process_reason = f"OAS 目录不完整：{root}"
        else:
            runner = Path(__file__).with_name("oas_runner.py")
            if not runner.exists():
                p.process_reason = "缺少 oas_runner.py"
            else:
                ok, why = _check_python_has_oas(oas_python, root)
                p.process = ok
                p.process_reason = "" if ok else why

    # ── 2. 配置写入 / 4. 截图 / 5. 建账号（都依赖 config 目录）──
    cfg = Path(oas_root) / "config" if oas_root else None
    if cfg is None or not cfg.is_dir():
        p.config_write_reason = "找不到 OAS 的 config 目录"
        p.screenshot_reason = "未设置 OAS_ROOT，无法映射截图路径"
        p.accounts_create_reason = "找不到 OAS 的 config 目录"
    else:
        writable = os.access(str(cfg), os.W_OK)
        p.config_write = writable
        p.config_write_reason = "" if writable else f"config 目录不可写：{cfg}"
        p.accounts_create = writable
        p.accounts_create_reason = p.config_write_reason
        # 截图：root 存在即可（路径映射用得到），不要求目录已存在
        p.screenshot = True

    # ── 3. 热加载 ──
    if not oas_server:
        p.config_hotload_reason = "未设置 OAS_SERVER_URL（改配置需重启生效）"
    else:
        try:
            # 探 `/script_menu` 而不是 `/`：OAS 的根路径本来就是 404，
            # 用 `/` 判活会把一个完全可用的 OASX 误报成「引擎未连接」。
            req = urllib.request.Request(oas_server.rstrip("/") + "/script_menu", method="GET")
            with urllib.request.urlopen(req, timeout=3) as r:
                p.config_hotload = r.status < 500
                if not p.config_hotload:
                    p.config_hotload_reason = f"OAS 返回 {r.status}"
        except Exception as e:  # noqa: BLE001
            p.config_hotload_reason = f"连不上 OAS（{type(e).__name__}）"

    _cache = p.to_dict()
    return _cache


def reset_cache():
    global _cache
    _cache = None
