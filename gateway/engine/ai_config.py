"""AI 托管的运行时配置：面板里能改，落盘 `gateway/ai-settings.json`（0600）。

以前的缺口：AI 托管只能靠环境变量打开，面板里没有任何入口 —— 功能是实现了，
但用户找不到开关，也看不到「有没有启用 / 今天还剩几次额度」。

优先级：**设置文件 > 环境变量 > 默认值**。

- 没有配置文件时，环境变量就是初始值（docker / systemd 部署照旧）；
- 面板保存过一次之后，以文件为准（所见即所得），环境变量只作为初始默认；
- API key 落盘明文（0600，已 gitignore），接口只返回掩码，不回传明文。
"""
from __future__ import annotations

import json
import os
from pathlib import Path

MODES = ("report", "auto")

DEFAULTS = {
    "api_key": "",
    "model": "deepseek-chat",
    "base_url": "https://api.deepseek.com",
    "mode": "report",
    "daily_limit": 20,
    "auto_learn": True,
}


def settings_path() -> Path:
    """配置文件位置；测试用 AI_SETTINGS_FILE 指到临时目录。"""
    p = os.environ.get("AI_SETTINGS_FILE")
    if p:
        return Path(p)
    # gateway/ai-settings.json（engine/ 的上一级）
    return Path(__file__).resolve().parents[1] / "ai-settings.json"


def _env_defaults() -> dict:
    try:
        limit = int(os.environ.get("AI_DAILY_LIMIT") or DEFAULTS["daily_limit"])
    except ValueError:
        limit = DEFAULTS["daily_limit"]
    return {
        "api_key": os.environ.get("AI_API_KEY", ""),
        "model": os.environ.get("AI_MODEL") or DEFAULTS["model"],
        "base_url": os.environ.get("AI_BASE_URL") or DEFAULTS["base_url"],
        "mode": os.environ.get("AI_MODE") or DEFAULTS["mode"],
        "daily_limit": limit,
    }


def _sanitize(raw: dict) -> dict:
    """宽松清洗（用于读文件）：坏值退回默认，不让一个手滑的配置把托管搞挂。"""
    cfg = dict(DEFAULTS)
    cfg.update(_env_defaults())
    if isinstance(raw, dict):
        for k in DEFAULTS:
            if k in raw:
                cfg[k] = raw[k]
    if cfg["mode"] not in MODES:
        cfg["mode"] = DEFAULTS["mode"]
    if not isinstance(cfg["model"], str) or not cfg["model"].strip():
        cfg["model"] = DEFAULTS["model"]
    if not isinstance(cfg["base_url"], str) or not cfg["base_url"].startswith(("http://", "https://")):
        cfg["base_url"] = DEFAULTS["base_url"]
    try:
        cfg["daily_limit"] = max(1, min(int(cfg["daily_limit"]), 500))
    except (TypeError, ValueError):
        cfg["daily_limit"] = DEFAULTS["daily_limit"]
    cfg["api_key"] = str(cfg["api_key"] or "").strip()
    return cfg


def load() -> dict:
    p = settings_path()
    raw = {}
    if p.is_file():
        try:
            raw = json.loads(p.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001 - 坏文件按默认继续，最多是没启用
            raw = {}
    return _sanitize(raw)


def validate(patch: dict) -> dict:
    """校验面板提交的字段；非法值抛 ValueError（接口层转 400）。"""
    if not isinstance(patch, dict):
        raise ValueError("请求体必须是对象")
    out: dict = {}
    if "mode" in patch:
        if patch["mode"] not in MODES:
            raise ValueError("mode 只能是 report 或 auto")
        out["mode"] = patch["mode"]
    if "model" in patch:
        model = str(patch["model"] or "").strip()
        if not model:
            raise ValueError("model 不能为空")
        out["model"] = model
    if "base_url" in patch:
        base = str(patch["base_url"] or "").strip().rstrip("/")
        if not base.startswith(("http://", "https://")):
            raise ValueError("base_url 必须以 http:// 或 https:// 开头")
        out["base_url"] = base
    if "daily_limit" in patch:
        try:
            limit = int(patch["daily_limit"])
        except (TypeError, ValueError):
            raise ValueError("daily_limit 必须是整数")
        if not 1 <= limit <= 500:
            raise ValueError("daily_limit 需在 1–500 之间")
        out["daily_limit"] = limit
    if "api_key" in patch:
        out["api_key"] = str(patch["api_key"] or "").strip()
    if "auto_learn" in patch:
        v = patch["auto_learn"]
        if isinstance(v, str):
            v = v.strip().lower() in ("1", "true", "yes", "on")
        out["auto_learn"] = bool(v)
    return out


def save(patch: dict) -> dict:
    """校验并落盘，返回清洗后的完整配置。"""
    clean = validate(patch)
    cfg = load()
    cfg.update(clean)
    p = settings_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(p.suffix + ".tmp")
    data = json.dumps(cfg, ensure_ascii=False, indent=2)
    tmp.write_text(data, encoding="utf-8")
    try:
        os.replace(tmp, p)
    except OSError:
        # 单容器把 ai-settings.json 单文件 bind mount 进容器，
        # overlay 里的 tmp -> 挂载点会 EXDEV；直接覆盖目标文件。
        p.write_text(data, encoding="utf-8")
        try:
            tmp.unlink()
        except OSError:
            pass
    try:
        os.chmod(p, 0o600)  # 里面有 key，只给运行 gateway 的用户
    except OSError:
        pass
    return cfg


def public(cfg: dict | None = None) -> dict:
    """给前端的视图：**永不返回 api_key 明文**。"""
    cfg = cfg or load()
    key = cfg.get("api_key") or ""
    return {
        "enabled": bool(key) and cfg.get("mode") in MODES,
        "mode": cfg.get("mode"),
        "model": cfg.get("model"),
        "base_url": cfg.get("base_url"),
        "daily_limit": cfg.get("daily_limit"),
        "key_set": bool(key),
        "key_hint": f"…{key[-4:]}" if len(key) >= 8 else "",
        "auto_learn": cfg.get("auto_learn", True),
    }
