"""FormSchema 投影测试（基于真实 args.json）。"""
import sys, json, collections
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from engine.schema import build_form_schema, flatten

ARGS = Path(__file__).resolve().parents[1] / "vendor/oas/module/config/argument/args.json"


def _schema():
    return build_form_schema(ARGS)


def test_real_args_loads():
    s = _schema()
    assert len(s["groups"]) > 100, len(s["groups"])
    total = sum(len(g["items"]) for g in s["groups"])
    assert total > 500, total


def test_no_empty_groups():
    for g in _schema()["groups"]:
        assert g["items"], f"空组：{g['id']}"


def test_types_are_contract_widgets():
    allowed = {"switch", "select", "number", "text", "time"}
    for g in _schema()["groups"]:
        for it in g["items"]:
            assert it["type"] in allowed, (it["key"], it["type"])


def test_internal_fields_hidden():
    keys = flatten(_schema())
    for hidden in ("Scheduler.Command", "Restart.Scheduler.Command"):
        assert hidden not in keys, hidden


def test_select_has_options():
    for g in _schema()["groups"]:
        for it in g["items"]:
            if it["type"] == "select":
                assert it.get("options"), f"select 无选项：{it['key']}"


def test_number_types_inferred():
    """input + int 值应被推断为 number。"""
    num = [it for g in _schema()["groups"] for it in g["items"] if it["type"] == "number"]
    assert len(num) > 50, len(num)


def test_scheduler_first():
    s = _schema()
    assert s["groups"][0]["id"] == "Scheduler", s["groups"][0]["id"]


def test_rev_stable():
    a = _schema()["rev"]
    b = _schema()["rev"]
    assert a == b


UI = Path(__file__).resolve().parents[0] / "ui-overrides.json"


def _schema_with_ui():
    return build_form_schema(ARGS, None, UI)


def test_ui_overrides_all_resolve():
    """覆盖表里每个 key 都必须存在于当前 args.json。

    OAS 升级后字段改名会让覆盖**静默失效**（界面上看不出差别，
    但「需重启」提示就没了），所以必须有测试兜住。
    """
    import json
    ui = json.loads(UI.read_text(encoding="utf-8"))
    keys = flatten(_schema_with_ui())
    missing = [k for k in ui if k not in keys]
    assert not missing, f"覆盖表中有不存在于 args.json 的 key：{missing}"


def test_requires_restart_applied():
    it = flatten(_schema_with_ui())
    assert it["Alas.Optimization.CombatScreenshotInterval"].get("requires_restart") is True
    assert it["Alas.Emulator.ScreenshotMethod"].get("requires_restart") is True


def test_presets_applied():
    it = flatten(_schema_with_ui())
    p = it["Alas.Optimization.CombatScreenshotInterval"].get("presets")
    assert p and "省电" in p and "极限" in p, p


def test_validate_merged_not_replaced():
    """覆盖表的 validate 应与已有 validate 合并。"""
    it = flatten(_schema_with_ui())
    v = it["Alas.Optimization.ScreenshotInterval"].get("validate")
    assert v.get("min") == 0.1 and v.get("max") == 5, v


def test_rev_changes_with_ui_mtime():
    a = _schema_with_ui()["rev"]
    b = build_form_schema(ARGS)["rev"]
    assert a != b, "带/不带覆盖表时 rev 应不同（缓存要能失效）"


def test_common_group_first():
    """「常用」组必须排第一且默认展开 —— 770 字段平铺时用户找不到重点。"""
    from pathlib import Path
    from engine.schema import build_form_schema
    root = Path(__file__).resolve().parents[1]
    sc = build_form_schema(root / "vendor/oas/module/config/argument/args.json",
                           None, root / "gateway/ui-overrides.json")
    g0 = sc["groups"][0]
    assert g0["id"] == "__common__", g0["id"]
    assert g0.get("defaultOpen") is True
    assert len(g0["items"]) >= 5, len(g0["items"])


def test_common_items_not_duplicated():
    """常用组里的字段必须从原组移除，否则同一字段出现两次，
    改了一处另一处还显示旧值，用户会以为没生效。"""
    from pathlib import Path
    from engine.schema import build_form_schema
    root = Path(__file__).resolve().parents[1]
    sc = build_form_schema(root / "vendor/oas/module/config/argument/args.json",
                           None, root / "gateway/ui-overrides.json")
    seen = {}
    for g in sc["groups"]:
        for it in g["items"]:
            seen[it["key"]] = seen.get(it["key"], 0) + 1
    dupes = {k: v for k, v in seen.items() if v > 1}
    assert not dupes, f"字段重复：{list(dupes)[:5]}"


def test_field_count_preserved():
    """抽组不能丢字段。"""
    from pathlib import Path
    from engine.schema import build_form_schema
    root = Path(__file__).resolve().parents[1]
    sc = build_form_schema(root / "vendor/oas/module/config/argument/args.json",
                           None, root / "gateway/ui-overrides.json")
    total = sum(len(g["items"]) for g in sc["groups"])
    assert total >= 700, f"字段数异常：{total}"


if __name__ == "__main__":
    fns = [(k, v) for k, v in sorted(globals().items()) if k.startswith("test_")]
    for name, fn in fns:
        fn(); print(f"✓ {name}")
    print(f"\n{len(fns)} passed")
