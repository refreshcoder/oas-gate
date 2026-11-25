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


if __name__ == "__main__":
    fns = [(k, v) for k, v in sorted(globals().items()) if k.startswith("test_")]
    for name, fn in fns:
        fn(); print(f"✓ {name}")
    print(f"\n{len(fns)} passed")
