"""任务中心的低心智负担视图：任务目录、开关、下一次执行时间。

不是第二套配置源：读写仍然是 OAS 的 config JSON / set_arg。
只暴露少量稳定字段，其他参数继续用高级配置面板。
"""
from __future__ import annotations

import json
import re
from pathlib import Path

CATALOG = [
    {"id": "daily_trifles", "label": "每日琐事", "category": "日常", "icon": "list-checks",
     "desc": "签到、邮件、每日小事务"},
    {"id": "wanted_quests", "label": "悬赏封印", "category": "日常", "icon": "search",
     "desc": "悬赏任务与协作邀请"},
    {"id": "kekkai_utilize", "label": "结界蹭卡", "category": "日常", "icon": "sprout",
     "desc": "好友结界寄养"},
    {"id": "delegation", "label": "式神委派", "category": "日常", "icon": "clipboard-list",
     "desc": "委派任务与奖励"},
    {"id": "orochi", "label": "八岐大蛇", "category": "副本", "icon": "swords",
     "desc": "御魂副本"},
    {"id": "evo_zone", "label": "觉醒副本", "category": "副本", "icon": "sparkles",
     "desc": "觉醒材料"},
    {"id": "gold_youkai", "label": "金币妖怪", "category": "副本", "icon": "coins",
     "desc": "金币副本"},
    {"id": "experience_youkai", "label": "经验妖怪", "category": "副本", "icon": "trending-up",
     "desc": "经验副本"},
    {"id": "nian", "label": "年兽", "category": "副本", "icon": "gift",
     "desc": "年兽副本"},
    {"id": "area_boss", "label": "地域鬼王", "category": "活动", "icon": "map",
     "desc": "地域鬼王声望"},
]

_BY_ID = {x["id"]: x for x in CATALOG}


def config_path(root: str | Path, aid: str) -> Path:
    return Path(root) / "config" / f"{aid}.json"


def read_config(root: str | Path, aid: str) -> dict:
    p = config_path(root, aid)
    return json.loads(p.read_text(encoding="utf-8")) if p.is_file() else {}


def _last_runs(root: str | Path, aid: str) -> dict[str, dict]:
    # 延迟 import，避免 task 模块被工具脚本导入时连带初始化 DB
    try:
        from engine.history import list_runs
        runs = list_runs(aid, limit=200) or []
    except Exception:  # noqa: BLE001
        runs = []
    out = {}
    for r in runs:
        task = str(r.get("task") or "")
        if task and task not in out:
            out[task] = {"result": r.get("result"), "at": r.get("at"),
                         "duration_s": r.get("duration_s")}
    return out


def list_tasks(root: str | Path, aid: str) -> list[dict]:
    cfg = read_config(root, aid)
    lasts = _last_runs(root, aid)
    out = []
    for meta in CATALOG:
        task = meta["id"]
        section = cfg.get(task)
        if not isinstance(section, dict):
            continue
        sched = section.get("scheduler") or {}
        last = lasts.get(task) or {}
        out.append({
            **meta,
            "enabled": bool(sched.get("enable")),
            "next_run": sched.get("next_run") or "",
            "last_result": last.get("result") or "",
            "last_at": last.get("at") or "",
            "last_duration_s": last.get("duration_s"),
        })
    return out


def catalog() -> list[dict]:
    return [dict(x) for x in CATALOG]


def task_meta(task: str) -> dict | None:
    return _BY_ID.get(task)


def validate_next_run(value: str) -> str:
    value = str(value or "").strip()
    if not re.match(r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}$", value):
        raise ValueError("next_run 需要 YYYY-MM-DD HH:MM:SS")
    return value


def patch_file(root: str | Path, aid: str, task: str, *, enabled: bool | None = None,
               next_run: str | None = None) -> dict:
    meta = task_meta(task)
    if meta is None:
        raise ValueError(f"不支持的任务：{task}")
    p = config_path(root, aid)
    if not p.is_file():
        raise FileNotFoundError(f"账号配置不存在：{p}")
    cfg = json.loads(p.read_text(encoding="utf-8"))
    section = cfg.get(task)
    if not isinstance(section, dict):
        raise ValueError(f"配置里没有任务：{task}")
    sched = section.setdefault("scheduler", {})
    if enabled is not None:
        sched["enable"] = bool(enabled)
    if next_run is not None:
        sched["next_run"] = validate_next_run(next_run)
    tmp = p.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(p)
    return {"task": task, "enabled": bool(sched.get("enable")),
            "next_run": sched.get("next_run") or ""}
