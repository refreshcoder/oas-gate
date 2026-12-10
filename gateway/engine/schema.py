"""OAS 活模型 -> FormSchema（契约 §7）。

**数据源是 OAS 自己的接口**，不是仓库里的构建产物：

    GET /script_menu        -> {"Daily Task": ["DailyTrifles", ...], ...}
    GET /{acc}/{task}/args  -> {group: [{name,title,description,default,value,type,enumEnum}]}

## 为什么不用 `module/config/argument/args.json`

那份文件是 `argument.yaml` 的构建产物，而本 fork 的 argument.yaml / task.yaml 还停在
**旧任务集**（GemsFarming / Sos / Event2 / Raid / Coalition / MaritimeEscort …）。
真实 ConfigModel 是 orochi / kekkai_utilize / daily_trifles / meta_demon …，两套命名
几乎不重叠 —— 1258 个 key 里只有 7 个能对上真实配置。所以旧配置页显示的是幽灵任务的
默认值，改完也写不到任何地方。OASX 不走 args.json，它读的就是 `/{task}/args`，
这也是它一直是对的、而这个页面一直是错的原因。

## 标签从哪来

OAS 的 i18n：`module/config/i18n/zh_CN.xml`（Qt TS）。`title` / `description` 就是
里面的 `<source>`。注意大小写不一致是常态（模型给 `layer`，XML 里是 `Layer`），
所以查表要大小写兜底。分组名同理：模型给 `orochi_config`，XML 里是 `OrochiConfig`。
"""
from __future__ import annotations

import html
import re
from pathlib import Path

# OAS 的原始类型 -> 前端的 5 种 widget（lib/form.ts）
_WIDGET = {
    "boolean": "switch",
    "integer": "number",
    "number": "number",
    "enum": "select",
    "date_time": "time",
    "time": "time",
    # time_delta 是 "D HH:MM:SS"，前端的 time 校验只认日期/时刻，按文本给
    "time_delta": "text",
    "multi_line": "text",
    "string": "text",
}

# 「常用」组：1277 个字段平铺时找不到重点。key 是 task.group.字段
# （任务名取 script_menu 里的写法，是 CamelCase：Script / Orochi …）。
_COMMON = (
    "Script.device.serial",
    "Script.device.screenshot_method",
    "Script.optimization.screenshot_interval",
    "Script.optimization.combat_screenshot_interval",
    "Script.optimization.when_task_queue_empty",
)

_PAIR = re.compile(r"<source>(.*?)</source>\s*<translation[^>]*>(.*?)</translation>", re.S)
_i18n_cache: dict = {"key": None, "exact": {}, "lower": {}}


def load_i18n(path) -> tuple[dict, dict]:
    """Qt TS -> ({source: 译文}, {小写 source: 译文})，带 mtime 缓存。"""
    if not path:
        return {}, {}
    p = Path(path)
    js = p.with_name("zh-CN.json")
    try:
        key = (str(p), p.stat().st_mtime, js.stat().st_mtime if js.exists() else 0)
    except OSError:
        return {}, {}
    if _i18n_cache["key"] != key:
        exact = {}
        # zh-CN.json 比 zh_CN.xml 新（含 nemu_ipc 等新词条），任务名也更准
        # （地域鬼王/逢魔之时 vs XML 的地狱鬼王/封魔之时），所以 JSON 优先，
        # XML 只用来补 JSON 缺的条目（尤其是部分较长的 help 文本）。
        try:
            import json
            data = json.loads(js.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                for k, v in data.items():
                    if isinstance(k, str) and isinstance(v, str) and v:
                        if v.strip().lower() == k.strip().lower():
                            continue  # broker->broker 这类占位
                        exact.setdefault(k, v)
        except Exception:  # noqa: BLE001
            pass
        try:
            text = p.read_text(encoding="utf-8")
        except OSError:
            text = ""
        for src, tr in _PAIR.findall(text):
            src = html.unescape(src).strip()
            tr = html.unescape(tr).strip()
            if src and tr:
                exact.setdefault(src, tr)
        _i18n_cache.update(key=key, exact=exact,
                           lower={k.lower(): v for k, v in exact.items()})
    return _i18n_cache["exact"], _i18n_cache["lower"]


def tr(i18n, text) -> str:
    """官方词典 -> 术语表/AI 缓存兜底 -> 原文（见 engine/i18n.py）。"""
    from engine import i18n as _i18n
    return _i18n.tr(i18n, text)


def tr_exact(i18n, text) -> str:
    """枚举值只查官方词典：ADB / scrcpy 这类不该被拆词翻译。"""
    from engine import i18n as _i18n
    return _i18n.tr_exact(i18n, text)


def camel(name: str) -> str:
    """snake_case -> CamelCase：orochi_config -> OrochiConfig（OAS 的分组命名习惯）。"""
    return "".join(p.capitalize() for p in str(name).split("_") if p)


def _item(task: str, group: str, raw: dict, i18n) -> dict | None:
    name = raw.get("name")
    if not name:
        return None
    oas_type = raw.get("type") or "string"
    kind = _WIDGET.get(oas_type, "text")
    item = {
        "key": f"{task}.{group}.{name}",
        "label": tr(i18n, raw.get("title") or name),
        "type": kind,
        "value": raw.get("value", raw.get("default")),
    }
    if kind == "select":
        item["options"] = [{"value": o, "label": tr_exact(i18n, o)}
                           for o in (raw.get("enumEnum") or [])]
    if raw.get("description"):
        desc = raw["description"]
        trd = tr(i18n, desc)
        # OAS 有 100+ 个 *_help 键在 XML/JSON 里都没有译文；直接显示
        # `adb_restart_help` 这种裸 key 比没有 help 更糟，索性省略。
        is_key = isinstance(desc, str) and " " not in desc and desc == desc.lower() and "_" in desc
        if trd != desc or not is_key:
            item["help"] = trd
    return item


def build_form_schema(args_by_task: dict, menu: dict, i18n=None) -> dict:
    """把 `/{task}/args` 的集合投影成 FormSchema。

    args_by_task: {任务名: {分组: [字段…]}}
    menu:         {分类: [任务名…]}（决定分组顺序）
    """
    i18n = i18n or ({}, {})
    groups: list[dict] = []
    seen_task = set()
    ordered = [t for tasks in (menu or {}).values() for t in tasks]
    # menu 里没列到的任务也照常展示，别静默丢
    ordered += [t for t in args_by_task if t not in set(ordered)]

    for task in ordered:
        if task in seen_task:
            continue
        seen_task.add(task)
        data = args_by_task.get(task) or {}
        if not data:
            continue
        task_label = tr(i18n, task)
        pos = {g: i for i, g in enumerate(data)}
        # 调度组排在本任务最前（Enable / NextRun 是天天要看的）
        names = sorted(data, key=lambda g: (g != "scheduler", pos[g]))
        for g in names:
            items = [it for it in (_item(task, g, raw, i18n) for raw in data[g]) if it]
            if not items:
                continue
            gname = tr(i18n, camel(g))
            if gname == camel(g):
                # camel 名（DemonBattleConfig）通常不在词典里；退回用 snake
                # 名做组合翻译（demon_battle_config -> 鬼王战斗配置）。
                gname = tr(i18n, g)
            groups.append({
                "id": f"{task}.{g}",
                "name": f"{task_label} · {gname}",
                "order": len(groups),
                "items": items,
            })

    # 「常用」：抽出来单独成组，排最前、默认展开。
    # 必须从原组移除，否则同一字段出现两次，改一处另一处还显示旧值。
    flat = {it["key"]: it for g in groups for it in g["items"]}
    common = [flat[k] for k in _COMMON if k in flat]
    if common:
        keep = {c["key"] for c in common}
        for g in groups:
            g["items"] = [it for it in g["items"] if it["key"] not in keep]
        groups = [g for g in groups if g["items"]]
        groups.insert(0, {"id": "__common__", "name": "常用", "order": -1,
                          "defaultOpen": True, "items": common})

    return {"groups": groups}


def flatten(schema: dict) -> dict[str, dict]:
    """key -> item，便于校验与依赖求值。"""
    return {it["key"]: it
            for g in schema.get("groups", []) for it in g.get("items", [])}
