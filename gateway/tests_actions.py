"""处方动作映射测试。"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from engine.actions import plan, PROCESS_ACTIONS, NON_EXECUTABLE


def test_restart_actions():
    for a in ("reconnect", "retry", "resume", "restart_game", "restart_emulator", "open_emulator"):
        how, why = plan(a)
        assert how == "restart" and why is None, (a, how, why)


def test_stop_actions():
    for a in ("skip", "stop_today"):
        how, why = plan(a)
        assert how == "stop" and why is None, (a, how, why)


def test_non_executable_returns_reason():
    for a in ("view_screenshot", "switch_device", "edit_routine", "open_config"):
        how, why = plan(a)
        assert how is None and why and len(why) > 4, (a, how, why)


def test_unknown_action():
    how, why = plan("definitely_not_an_action")
    assert how is None and why, (how, why)


def test_no_overlap_between_tables():
    """一个动作不能既在可执行表又在不可执行表。"""
    assert not (set(PROCESS_ACTIONS) & set(NON_EXECUTABLE)), \
        set(PROCESS_ACTIONS) & set(NON_EXECUTABLE)


def test_every_action_has_verdict():
    """契约 error.actions[] 里的每个动作都要有明确归属。"""
    contract = {"reconnect", "open_emulator", "switch_device", "restart_game",
                "restart_emulator", "view_screenshot", "skip", "rescan",
                "stop_today", "switch_routine", "retry", "later", "resume",
                "edit_routine", "disable_task", "open_config", "use_recommended"}
    missing = [a for a in contract if plan(a) == (None, "该动作无法由后台执行")]
    assert not missing, f"未覆盖：{missing}"


if __name__ == "__main__":
    fns = [(k, v) for k, v in sorted(globals().items()) if k.startswith("test_")]
    for name, fn in fns:
        fn(); print(f"✓ {name}")
    print(f"\n{len(fns)} passed")
