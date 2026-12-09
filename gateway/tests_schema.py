"""FormSchema：OAS 活模型 -> 前端表单。

数据源是 `/{acc}/{task}/args`，不是仓库里的 args.json（那份是旧任务集的构建产物，
详见 engine/schema.py）。所以这里用 fixture 而不是读磁盘上的真实文件。
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from engine.schema import build_form_schema, camel, flatten, tr

MENU = {
    "Daily Task": ["Orochi", "KekkaiUtilize"],
    "Guild": ["KekkaiUtilize"],        # menu 里重复出现的任务只应展示一次
}
ARGS = {
    "Orochi": {
        "scheduler": [
            {"name": "enable", "title": "Enable", "description": "enable_help",
             "default": False, "value": True, "type": "boolean"},
            {"name": "next_run", "title": "Next Run", "default": "",
             "value": "2026-12-02 11:00:00", "type": "date_time"},
        ],
        "orochi_config": [
            {"name": "layer", "title": "layer", "default": "悲鸣", "value": "拾层",
             "type": "enum", "enumEnum": ["拾层", "悲鸣"]},
            {"name": "limit_time", "title": "Limit Time", "default": "00:30:00",
             "value": "01:00:00", "type": "time"},
            {"name": "success_interval", "title": "Success Interval", "default": "P1D",
             "value": "01 00:00:00", "type": "time_delta"},
        ],
    },
    "KekkaiUtilize": {
        "scheduler": [
            {"name": "enable", "title": "Enable", "default": False, "value": False,
             "type": "boolean"},
        ],
    },
}

EXACT = {
    "Enable": "启用该功能",
    "Layer": "挑战层数",
    "Scheduler": "任务调度",
    "OrochiConfig": "副本",
    "Orochi": "八岐大蛇",
    "KekkaiUtilize": "结界寄养",
    "enable_help": "把这个任务加入调度器",
}
I18N = (EXACT, {k.lower(): v for k, v in EXACT.items()})


def _schema():
    return build_form_schema(ARGS, MENU, I18N)


def test_group_ids_are_task_dot_group():
    ids = [g["id"] for g in _schema()["groups"]]
    assert "Orochi.scheduler" in ids and "Orochi.orochi_config" in ids, ids
    assert ids.count("KekkaiUtilize.scheduler") == 1, ids


def test_keys_are_the_config_path():
    """key 就是 OAS 的命名空间，也就是配置文件里的 JSON 路径 —— 两边必须一致。"""
    keys = flatten(_schema())
    for k in ("Orochi.scheduler.enable", "Orochi.orochi_config.layer",
              "KekkaiUtilize.scheduler.enable"):
        assert k in keys, k


def test_values_are_live_not_default():
    it = flatten(_schema())["Orochi.orochi_config.layer"]
    assert it["value"] == "拾层", it          # default 是「悲鸣」
    assert flatten(_schema())["Orochi.scheduler.enable"]["value"] is True


def test_widget_mapping():
    keys = flatten(_schema())
    assert keys["Orochi.scheduler.enable"]["type"] == "switch"
    assert keys["Orochi.scheduler.next_run"]["type"] == "time"
    assert keys["Orochi.orochi_config.limit_time"]["type"] == "time"
    # time_delta 是 "01 00:00:00"，前端 time 校验只认日期/时刻，按文本给
    assert keys["Orochi.orochi_config.success_interval"]["type"] == "text"
    sel = keys["Orochi.orochi_config.layer"]
    assert sel["type"] == "select"
    assert [o["value"] for o in sel["options"]] == ["拾层", "悲鸣"]


def test_only_contract_widgets():
    allowed = {"switch", "select", "number", "text", "time"}
    for it in flatten(_schema()).values():
        assert it["type"] in allowed, (it["key"], it["type"])


def test_group_name_is_chinese():
    names = {g["id"]: g["name"] for g in _schema()["groups"]}
    assert names["Orochi.orochi_config"] == "八岐大蛇 · 副本", names
    assert names["Orochi.scheduler"] == "八岐大蛇 · 任务调度", names


def test_label_falls_back_and_ignores_case():
    """模型给 `layer`，XML 里是 `Layer` —— 大小写不一致是常态。"""
    keys = flatten(_schema())
    assert keys["Orochi.orochi_config.layer"]["label"] == "挑战层数"
    # 官方词典没有，但兜底术语表能翻（见 engine/i18n.py）
    assert keys["Orochi.orochi_config.limit_time"]["label"] == "限制时间"
    assert keys["Orochi.scheduler.enable"]["help"] == "把这个任务加入调度器"


def test_scheduler_first_within_task():
    ids = [g["id"] for g in _schema()["groups"]]
    assert ids.index("Orochi.scheduler") < ids.index("Orochi.orochi_config"), ids


def test_no_empty_groups():
    for g in _schema()["groups"]:
        assert g["items"], g["id"]


def test_camel():
    assert camel("orochi_config") == "OrochiConfig"
    assert camel("scheduler") == "Scheduler"
    assert camel("main_2") == "Main2"


def test_tr_unknown_returns_input():
    assert tr(I18N, "不存在的标题") == "不存在的标题"
    assert tr(I18N, "") == ""


def test_task_missing_from_menu_still_shown():
    """menu 漏了某个任务也不能静默丢字段。"""
    sc = build_form_schema(ARGS, {"Daily Task": ["Orochi"]}, I18N)
    assert "KekkaiUtilize.scheduler" in [g["id"] for g in sc["groups"]]


def test_no_duplicate_keys_with_common():
    """「常用」抽走后同一字段只能出现一次，否则改一处另一处还显示旧值。"""
    args = {"Script": {"optimization": [
        {"name": "screenshot_interval", "title": "x", "default": 0.3, "value": 0.3,
         "type": "number"},
        {"name": "combat_screenshot_interval", "title": "y", "default": 1.0, "value": 1.0,
         "type": "number"},
    ]}}
    sc = build_form_schema(args, {"Script": ["Script"]}, I18N)
    keys = [it["key"] for g in sc["groups"] for it in g["items"]]
    assert len(keys) == len(set(keys)), keys


def test_common_extracted_when_present():
    args = {"Script": {"optimization": [
        {"name": "screenshot_interval", "title": "x", "default": 0.3, "value": 0.3,
         "type": "number"},
        {"name": "combat_screenshot_interval", "title": "y", "default": 1.0, "value": 1.0,
         "type": "number"},
    ]}}
    sc = build_form_schema(args, {"Script": ["Script"]}, I18N)
    assert sc["groups"][0]["id"] == "__common__", [g["id"] for g in sc["groups"]]
    assert sc["groups"][0]["defaultOpen"] is True
    assert len(sc["groups"][0]["items"]) == 2
    assert len(sc["groups"]) == 1          # 原组被抽空后不再显示


if __name__ == "__main__":
    fns = [(k, v) for k, v in sorted(globals().items()) if k.startswith("test_")]
    for name, fn in fns:
        fn(); print(f"✓ {name}")
    print(f"\n{len(fns)} passed")
