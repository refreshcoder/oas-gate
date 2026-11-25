"""热加载：key -> OAS 路径映射 + 降级行为。"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from engine.hotload import split_key, _convert_underscore, infer_types, push_to_oas


def test_underscore_conversion_matches_oas():
    """必须与 OAS 的 convert_to_underscore 一致。"""
    assert _convert_underscore("CombatScreenshotInterval") == "combat_screenshot_interval"
    assert _convert_underscore("Serial") == "serial"
    assert _convert_underscore("already_snake") == "already_snake"
    assert _convert_underscore("Fleet1") == "fleet_1"


def test_alas_maps_to_script_task():
    """核实自 screenshot.py:159 —— config.script.optimization.x"""
    assert split_key("Alas.Optimization.CombatScreenshotInterval") == (
        "script", "optimization", "combat_screenshot_interval")
    assert split_key("Alas.Emulator.Serial") == ("script", "emulator", "serial")


def test_three_segment_generic():
    assert split_key("Main.Campaign.Event") == ("main", "campaign", "event")


def test_two_segment():
    assert split_key("Scheduler.NextRun") == ("scheduler", "scheduler", "next_run")


def test_bad_key():
    assert split_key("nonsense") is None


def test_infer_types():
    assert infer_types("switch") == "boolean"
    assert infer_types("number") == "number"
    assert infer_types("time") == "date_time"
    assert infer_types("select") == "string"
    assert infer_types(None) == "string"


def test_push_unreachable_falls_back():
    ok, msg = push_to_oas("http://127.0.0.1:9", "acc",
                          "Alas.Optimization.ScreenshotInterval", 1.0,
                          types="number", timeout=0.5)
    assert not ok and "连不上" in msg, msg


def test_push_rejects_bad_key():
    ok, msg = push_to_oas("http://127.0.0.1:9", "acc", "badkey", 1)
    assert not ok and "格式" in msg, msg


if __name__ == "__main__":
    fns = [(k, v) for k, v in sorted(globals().items()) if k.startswith("test_")]
    for name, fn in fns:
        fn(); print(f"✓ {name}")
    print(f"\n{len(fns)} passed")
