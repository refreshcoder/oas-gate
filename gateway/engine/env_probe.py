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
| `process` | OAS server 可达（能通过 HTTP 启停账号） | 开始/暂停/重连/重启 全部隐藏 |
| `config_write` | OAS_ROOT 下有 config 目录且可写 | 配置页只读 |
| `config_hotload` | 配上 OAS_SERVER_URL 且能连通 | 改配置需重启才生效（仍可写，但提示） |
| `screenshot` | 有 OAS_ROOT（能映射截图路径） | 隐藏「看截图」 |
| `accounts_create` | config 目录可写 | 隐藏向导的「开始」 |
"""
from __future__ import annotations

import os
import time
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path

# 探测结果缓存：环境不会在进程运行期间变化，探一次就够。
# 但**不要**缓存失败结果给用户看死——提供 refresh 用。
_cache: dict | None = None
_cache_at: float = 0.0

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


def probe(oas_root: str | None, oas_python: str, oas_server: str,
          event_root: str | None, *, refresh: bool = False) -> dict:
    """返回 {capabilities:[...], checks:{...}}。结果缓存。"""
    global _cache, _cache_at
    if _cache is not None and not refresh and (time.time() - _cache_at) < 30:
        return _cache

    p = Probe()

    # ── 1. 账号控制：现在只经 OAS server HTTP，不再由 gateway 起进程 ──
    if not oas_root:
        p.process_reason = "未设置 OAS_ROOT"
    elif not oas_server:
        p.process_reason = "未设置 OAS_SERVER_URL，无法启停账号"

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

    # 账号控制能力 = OAS server 可达；和 hotload 共用同一次探活结果
    if oas_root and oas_server:
        p.process = p.config_hotload
        p.process_reason = "" if p.process else p.config_hotload_reason

    _cache = p.to_dict()
    _cache_at = time.time()
    return _cache


def reset_cache():
    global _cache, _cache_at
    _cache = None
    _cache_at = 0.0
