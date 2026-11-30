"""args.json -> FormSchema 投影（M2）。

**数据源是 OAS 的真实产物** `module/config/argument/args.json`（57 组 / 1200+ 字段），
不去重新解析 argument.yaml —— 那是 OAS 的构建输入，重新实现一遍必然漂移。

真实字段（核实自 vendor/oas @ 69b7ca1a）：

```json
{"type": "checkbox|select|input|datetime|textarea|storage|lock",
 "value": <any>,
 "option": [...] | ["<选项来源名>"],      // 引用时可从 options.json 取
 "display": "hide|disabled",
 "validate": "datetime|<name>"}
```

契约 `event-contract.md §7` 里的 8 种 widget（switch|select|number|text|time|
duration|slider|team）是**面向 UI 的归一化类型**，需要从 OAS 的 7 种原始类型映射过来。
"""
from __future__ import annotations

import json
from pathlib import Path

# OAS 原始 type -> 契约 widget 类型
_TYPE_MAP = {
    "checkbox": "switch",
    "select": "select",
    "input": "text",        # 下面按 value 类型细化为 number
    "datetime": "time",
    "textarea": "text",
    "storage": "storage",   # 不属于 8 种，前端按"只读 JSON"处理
    "lock": "text",
}

# display 语义
_DISPLAY = {"hide", "disabled"}

# 这些 key 是调度器内部字段，界面上不该出现
_ALWAYS_HIDE = {"Command", "Storage"}

# 分组展示名（OAS 的组名多为驼峰任务名）
_GROUP_LABEL = {
    "Alas": "总控",
    "General": "通用",
    "Restart": "重启",
    "Main": "主界面",
    "Main2": "主界面（二）",
    "Main3": "主界面（三）",
    "Scheduler": "调度",
    "Emulator": "模拟器",
    "Fleet": "舰队",
    "EventGeneral": "活动（通用）",
    "TaskBalancer": "任务平衡",
}


def _kind(raw_type: str, value) -> str:
    w = _TYPE_MAP.get(raw_type, "text")
    if w == "text" and isinstance(value, (int, float)) and not isinstance(value, bool):
        return "number"
    return w


def _options(raw: dict, options_index: dict) -> list[dict] | None:
    opt = raw.get("option")
    if not isinstance(opt, list):
        return None
    # ["<名字>"] 形式是从 options.json 取的引用
    if len(opt) == 1 and isinstance(opt[0], str) and opt[0] in options_index:
        opt = options_index[opt[0]]
    elif len(opt) == 1 and isinstance(opt[0], str) and "\n" not in opt[0] and len(opt[0]) < 64:
        # 引用型（如 campaign_main）：仓库里没有 options.json，给可读兜底，
        # 避免渲染成空下拉把用户卡住
        return [{"value": opt[0], "label": opt[0]}]
    out = []
    for o in opt:
        if isinstance(o, dict):
            out.append({"value": o.get("value"), "label": str(o.get("label", o.get("value")))})
        else:
            out.append({"value": o, "label": str(o)})
    return out


def _validate(raw: dict, kind: str) -> dict | None:
    v = raw.get("validate")
    if v is None:
        return None
    if kind == "number":
        # OAS 的 validate 常是字符串名，没有 min/max；给个安全兜底
        return {"message": "请输入数字"}
    if v == "datetime":
        return {"message": "格式：YYYY-MM-DD HH:MM:SS"}
    return {"message": str(v)}


def _item(group: str, key: str, raw: dict, options_index: dict) -> dict | None:
    if not isinstance(raw, dict) or "value" not in raw:
        return None
    if key in _ALWAYS_HIDE:
        return None
    display = raw.get("display")
    value = raw.get("value")
    kind = _kind(raw.get("type", "input"), value)

    item = {
        "key": f"{group}.{key}",
        "label": key,
        "type": kind,
        "value": value,
    }
    opts = _options(raw, options_index)
    if opts:
        item["options"] = opts
    val = _validate(raw, kind)
    if val:
        item["validate"] = val

    # display=disabled：展示但不可编辑（对应 UI-SPEC「置灰而非隐藏」）
    if display == "disabled":
        item["disabled"] = True
    elif display == "hide":
        # 真正隐藏的字段不渲染（调度器内部量）
        return None

    return item


_SUB_LABEL = {
    "Emulator": "模拟器",
    "Error": "错误处理",
    "Optimization": "优化",
    "DropRecord": "掉落记录",
    "Retirement": "退役",
    "Enhance": "强化",
    "Campaign": "战役",
    "StopCondition": "停止条件",
    "Fleet": "舰队",
    "Submarine": "潜艇",
    "Emotion": "心情",
    "HpControl": "血量控制",
    "EnemyPriority": "敌人优先级",
}


def _display_name(group_id: str) -> str:
    if group_id in _GROUP_LABEL:
        return _GROUP_LABEL[group_id]
    if "." in group_id:
        head, _, tail = group_id.partition(".")
        return f"{_SUB_LABEL.get(tail, tail)}（{head}）"
    return group_id


def _group_order(names: list[str]) -> list[str]:
    """组排序：Scheduler 最前，其次任务组（无 '.'），再到 xxx.Scheduler / xxx.Storage。"""
    def key(n: str):
        if n == "Scheduler":
            return (0, n)
        if n.endswith(".Scheduler"):
            return (1, n)
        if n.endswith(".Storage"):
            return (9, n)
        return (5, n)
    return sorted(names, key=key)


# x-ui 覆盖表：补 OAS args.json 里缺的「给人看的语义」
# （help/unit/depends_on/requires_restart/presets/impact）。
# 方案 B：不改 OAS 源码，在 gateway 侧维护；上游合并 x-ui 后可删。
_UI_FIELDS = ("help", "unit", "depends_on", "requires_restart", "presets", "impact", "common")


def load_ui_overrides(path: Path | None) -> dict:
    if not path or not Path(path).exists():
        return {}
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except Exception:
        return {}


def _apply_ui(item: dict, ui: dict) -> dict:
    """把 x-ui 覆盖到 item 上。validate 是合并而不是替换。"""
    for f in _UI_FIELDS:
        if f in ui:
            item[f] = ui[f]
    if "validate" in ui:
        merged = dict(item.get("validate") or {})
        merged.update(ui["validate"])
        item["validate"] = merged
    return item


def build_form_schema(args_path: Path, options_path: Path | None = None,
                      ui_path: Path | None = None) -> dict:
    """把 args.json 投影成 FormSchema。返回 {"rev", "groups": [...]}。

    真实 args.json 是**三层**结构：
        { "<任务组>": { "<子组>": { "<字段>": {...} } } }
    子组通常是 Scheduler / Storage 或全局组名。投影时把非 Scheduler 的
    子组拼成 `任务.子组` 作为展示组，避免 57 个组里出现同名 Scheduler。
    """
    args_path = Path(args_path)
    raw_args = json.loads(args_path.read_text(encoding="utf-8"))

    ui_overrides = load_ui_overrides(ui_path)

    options_index: dict = {}
    if options_path and Path(options_path).exists():
        try:
            options_index = json.loads(Path(options_path).read_text(encoding="utf-8"))
        except Exception:
            options_index = {}

    # 先把所有 (组名, 子dict) 收集起来
    buckets: dict[str, dict] = {}
    for gname, gval in raw_args.items():
        if not isinstance(gval, dict):
            continue
        # 顶层是否已经是 {字段: {...}} 两层？
        is_leaf = all(isinstance(v, dict) and "value" in v for v in gval.values()) and gval
        if is_leaf:
            buckets[gname] = gval
            continue
        for sub, sval in gval.items():
            if not isinstance(sval, dict):
                continue
            title = sub if sub == "Scheduler" else f"{gname}.{sub}"
            buckets.setdefault(title, {}).update(sval)

    groups = []
    for order_i, gname in enumerate(_group_order(list(buckets))):
        items = []
        for key, raw in buckets[gname].items():
            it = _item(gname, key, raw, options_index)
            if it:
                ui = ui_overrides.get(it["key"])
                if ui:
                    _apply_ui(it, ui)
                items.append(it)
        if not items:
            continue
        order = 0 if gname == "Scheduler" else order_i + 10
        groups.append({
            "id": gname,
            "name": _display_name(gname),
            "order": order,
            "items": items,
        })

    groups.sort(key=lambda g: (g["order"], g["id"]))

    # ── 「常用」组 ──
    # 770 个字段平铺，用户找不到最常动的几个。把 ui-overrides 里标了
    # `common: true` 的项抽出来单独成组，排在最前、默认展开。
    #
    # 注意：**从原组里移除**这些项，避免同一个字段出现两次
    #（用户改了 A 组的，B 组还显示旧值，会以为没生效）。
    common_items: list[dict] = []
    for g in groups:
        keep = []
        for it in g["items"]:
            if it.get("common"):
                common_items.append(it)
            else:
                keep.append(it)
        g["items"] = keep
    groups = [g for g in groups if g["items"]]

    if common_items:
        # 按 override 里的顺序排：调度开关 → 设备 → 性能 → 策略
        ORDER = [
            "Scheduler.Enable", "Scheduler.NextRun",
            "Alas.Emulator.Serial", "Alas.Emulator.ScreenshotMethod",
            "Alas.Optimization.ScreenshotInterval",
            "Alas.Optimization.CombatScreenshotInterval",
            "Alas.Optimization.WhenTaskQueueEmpty",
        ]
        common_items.sort(key=lambda it: ORDER.index(it["key"]) if it["key"] in ORDER else 999)
        groups.insert(0, {
            "id": "__common__",
            "name": "常用",   # 数量由前端统一渲染，避免两处都加括号
            "order": -1,
            "defaultOpen": True,
            "items": common_items,
        })

    st = args_path.stat()
    rev = f"{int(st.st_mtime)}-{st.st_size}"
    if ui_path and Path(ui_path).exists():
        ust = Path(ui_path).stat()
        rev += f"/ui{int(ust.st_mtime)}"
    return {"rev": rev, "groups": groups, "ui_overrides": len(ui_overrides)}


def flatten(schema: dict) -> dict[str, dict]:
    """key -> item，便于校验与依赖求值。"""
    out = {}
    for g in schema.get("groups", []):
        for it in g.get("items", []):
            out[it["key"]] = it
    return out
