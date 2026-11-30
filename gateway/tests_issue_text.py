"""处方文案：人话化 + 永不返回空串。"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from engine.issue_text import describe, title


def test_human_takeover_with_slots():
    d = describe("HUMAN_TAKEOVER", {"task": "Orochi", "times": 3})
    assert "Orochi" in d and "3" in d
    assert "继续" in d and "跳过" in d


def test_human_takeover_without_task():
    """只有次数也要能说清楚。"""
    d = describe("HUMAN_TAKEOVER", {"times": 3})
    assert "3" in d and "连续失败" in d


def test_human_takeover_no_slots():
    d = describe("HUMAN_TAKEOVER", {})
    assert "引擎已主动停下" in d


def test_emulator_with_task():
    d = describe("EMULATOR_UNREACHABLE", {"task": "Orochi", "retry": 3})
    assert "Orochi" in d and "重连" in d


def test_unknown_screen_mentions_screenshot():
    d = describe("UNKNOWN_SCREEN", {})
    assert "截图" in d


def test_all_codes_have_chinese():
    """所有已知错误码都必须给出中文说明，不能漏成英文。"""
    for code in ["EMULATOR_UNREACHABLE", "GAME_CRASHED", "UNKNOWN_SCREEN",
                 "RESOURCE_EMPTY", "ACTIVITY_ENDED", "NETWORK",
                 "CONFIG_INVALID", "HUMAN_TAKEOVER"]:
        d = describe(code, {})
        assert d, f"{code} 返回空"
        assert any('\u4e00' <= ch <= '\u9fff' for ch in d), f"{code} 不含中文：{d}"


def test_never_returns_empty_even_for_unknown_code():
    assert describe("SOMETHING_NEW", {})
    assert describe(None, {})
    assert describe("", {})


def test_falls_back_to_hint_for_unknown_code():
    d = describe("SOMETHING_NEW", {"hint": "raw engine text"})
    assert d == "raw engine text"


def test_prefers_template_over_hint():
    """有模板时不用 hint（hint 是引擎原文，可能含英文）。"""
    d = describe("HUMAN_TAKEOVER", {"times": 3, "hint": "Request human takeover"})
    assert "Request human takeover" not in d


def test_bad_times_value_doesnt_crash():
    assert describe("HUMAN_TAKEOVER", {"times": "abc"})
    assert describe("HUMAN_TAKEOVER", {"times": None})


def test_title_mapping():
    assert title("EMULATOR_UNREACHABLE") == "模拟器未响应"
    assert title("HUMAN_TAKEOVER") == "需要人工处理"
    assert title("NEW_CODE") == "需要处理"
    assert title(None) == "需要处理"


def test_no_english_leak():
    """UI-SPEC §4.2：卡片正文不能出现裸英文异常名/日志。"""
    bad = ["Request human takeover", "EmulatorNotRunningError", "GameStuckError",
           "Error:", "Traceback"]
    for code in ["EMULATOR_UNREACHABLE", "GAME_CRASHED", "HUMAN_TAKEOVER",
                 "NETWORK", "UNKNOWN_SCREEN"]:
        d = describe(code, {})
        for b in bad:
            assert b not in d, f"{code} 泄漏了 {b}：{d}"


def test_consecutive_errors_dont_erase_fields():
    """同一次故障连发多条 error 时，后者的空字段不能抹掉前者的有效信息。

    真实场景：OAS 先打 "Task `Orochi` failed 3 times"（带 task/times），
    紧接着打 "Request human takeover"（不带）。若后者直接覆盖，
    处方卡片就退化成「引擎已主动停下」，丢掉任务名和次数。
    """
    # 模拟 main.py 的合并逻辑
    prev = {"code": "HUMAN_TAKEOVER", "hint": "任务 Orochi 连续失败 3 次",
            "task": "Orochi", "times": 3, "screen_dir": "/a/b"}
    new = {"code": "HUMAN_TAKEOVER", "hint": "Request human takeover",
           "task": None, "times": None, "screen_dir": None}
    merged = dict(prev)
    merged.update({
        "hint": new.get("hint") or prev.get("hint"),
        "screen_dir": new.get("screen_dir") or prev.get("screen_dir"),
        "task": new.get("task") or prev.get("task"),
        "times": new.get("times") or prev.get("times"),
    })
    assert merged["task"] == "Orochi"
    assert merged["times"] == 3
    assert merged["screen_dir"] == "/a/b"

    # 合并后应渲染出完整文案
    d = describe(merged["code"], merged)
    assert "Orochi" in d and "3" in d


if __name__ == "__main__":
    fns = [(k, v) for k, v in sorted(globals().items()) if k.startswith("test_")]
    for name, fn in fns:
        fn(); print(f"✓ {name}")
    print(f"\n{len(fns)} passed")
