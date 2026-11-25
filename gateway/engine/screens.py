"""截图给 AI 看：路径映射 + 挑选 + 编码。

## 边界：截图仍然**不进事件流**

契约 `event-contract.md §1` 规定「大对象（截图）不进事件，只带 screen_id」。
本次没有破坏它——事件里只带路径字符串 `screen_dir`，图片只在
AI 需要时由 gateway **按需读取**，读完即弃，不入库、不广播。

## 路径映射（关键坑）

OAS 跑在 Docker 里时，日志里打的是**容器内路径**：

    /app/OnmyojiAutoScript/log/error/1794326426183

而宿主机上同一份文件在：

    /path/to/oas/log/error/1794326426183

`scripts/oas-docker.sh` 把 `vendor/oas` 挂到 `/app/OnmyojiAutoScript`，
所以映射规则就是「把容器根替换成宿主 OAS_ROOT」。用 `OAS_CONTAINER_ROOT`
可覆盖（默认 `/app/OnmyojiAutoScript`）。
"""
from __future__ import annotations

import base64
import os
from pathlib import Path

DEFAULT_CONTAINER_ROOT = "/app/OnmyojiAutoScript"

# 单张图超过这个大小就不发给模型（base64 后还要膨胀 33%）
MAX_IMAGE_BYTES = 3 * 1024 * 1024

# 最多给几张：OAS 一次会存 60 张，全发既贵又没必要
MAX_IMAGES = 3


def resolve_path(raw: str, oas_root: Path | None,
                 container_root: str | None = None) -> Path | None:
    """把日志里的路径映射到宿主机可读的真实路径。找不到返回 None。"""
    if not raw:
        return None
    container_root = (container_root or os.environ.get("OAS_CONTAINER_ROOT")
                      or DEFAULT_CONTAINER_ROOT).rstrip("/")
    p = raw.strip()

    # 1) 容器内路径 -> 宿主 OAS_ROOT
    if p.startswith(container_root) and oas_root:
        mapped = Path(oas_root) / p[len(container_root):].lstrip("/")
        if mapped.exists():
            return mapped

    # 2) 本来就是可读的宿主路径
    cand = Path(p)
    if cand.exists():
        return cand

    # 3) 相对路径：相对 OAS_ROOT
    if oas_root and not cand.is_absolute():
        rel = Path(oas_root) / cand
        if rel.exists():
            return rel

    return None


def pick_images(screen_dir: Path, limit: int = MAX_IMAGES) -> list[Path]:
    """从错误截图目录里挑最有代表性的几张。

    OAS 存的是**最近 60 张**（`script.py:118` 遍历 screenshot_deque），
    按文件名时间戳排序后，最后几张才是出错时刻的画面。
    """
    if not screen_dir or not screen_dir.is_dir():
        return []
    pngs = sorted(screen_dir.glob("*.png"))
    if not pngs:
        return []
    # 取最后 N 张（出错前后），但也不全取——中间的才是"卡住"的那一刻
    tail = pngs[-limit:]
    out = []
    for p in tail:
        try:
            if p.stat().st_size <= MAX_IMAGE_BYTES:
                out.append(p)
        except OSError:
            continue
    return out


def encode(path: Path) -> tuple[str, str] | None:
    """返回 (mime, base64)。失败返回 None。"""
    try:
        data = path.read_bytes()
    except OSError:
        return None
    if len(data) > MAX_IMAGE_BYTES:
        return None
    ext = path.suffix.lower()
    mime = "image/png" if ext == ".png" else "image/jpeg" if ext in (".jpg", ".jpeg") else "image/png"
    return mime, base64.b64encode(data).decode("ascii")


def collect_images(screen_dir_raw: str | None, oas_root: Path | None,
                   container_root: str | None = None,
                   limit: int = MAX_IMAGES) -> list[tuple[str, str]]:
    """一步到位：原始路径 -> [(mime, base64)]。任何异常都返回空列表。"""
    try:
        d = resolve_path(screen_dir_raw or "", oas_root, container_root)
        if not d:
            return []
        out = []
        for p in pick_images(d, limit):
            enc = encode(p)
            if enc:
                out.append(enc)
        return out
    except Exception:
        return []
