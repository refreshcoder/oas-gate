"""AI 托管：解析安全性、触发条件、额度、降级。"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from engine.ai_ops import (parse_decision, build_prompt, Quota, FailureRecord,
                           Decision, SELF_HEAL_THRESHOLD)
from engine.ai_orchestrator import AiOps, AI_COOLDOWN

ALLOWED = ["reconnect", "open_emulator"]


# ── 解析安全（最关键）────────────────────────────────────
def test_valid_decision():
    d = parse_decision('{"action":"reconnect","reason":"模拟器没响应","confidence":0.9}', ALLOWED)
    assert d.ok and d.action == "reconnect" and d.confidence == 0.9


def test_rejects_action_not_in_allowed():
    d = parse_decision('{"action":"stop_today","reason":"x","confidence":0.9}', ALLOWED)
    assert not d.ok and "不在允许列表" in d.error


def test_rejects_invented_action():
    d = parse_decision('{"action":"delete_everything","reason":"x"}', ALLOWED)
    assert not d.ok and "不在允许列表" in d.error


def test_accepts_null_action_as_decline():
    d = parse_decision('{"action":null,"reason":"没有合适动作"}', ALLOWED)
    assert not d.ok and d.error == "model_declined"


def test_rejects_prose():
    d = parse_decision("我觉得应该重连一下。", ALLOWED)
    assert not d.ok and "不是 JSON" in d.error


def test_rejects_empty():
    assert not parse_decision("", ALLOWED).ok
    assert not parse_decision("   ", ALLOWED).ok


def test_tolerates_markdown_fence():
    d = parse_decision('```json\n{"action":"reconnect","reason":"x","confidence":0.5}\n```', ALLOWED)
    assert d.ok and d.action == "reconnect"


def test_tolerates_extra_text():
    d = parse_decision('好的，结论如下：\n{"action":"reconnect","reason":"x","confidence":0.7}\n以上。', ALLOWED)
    assert d.ok and d.action == "reconnect"


def test_confidence_clamped():
    d = parse_decision('{"action":"reconnect","confidence":9}', ALLOWED)
    assert d.ok and d.confidence == 1.0
    d2 = parse_decision('{"action":"reconnect","confidence":-3}', ALLOWED)
    assert d2.confidence == 0.0


def test_bad_json():
    assert not parse_decision('{"action": "reconnect"', ALLOWED).ok


# ── 额度 ────────────────────────────────────────────────
def test_quota_limit():
    q = Quota(daily_limit=2)
    assert q.remaining("a", 1000.0) == 2
    assert q.consume("a", 1000.0)
    assert q.consume("a", 1000.0)
    assert not q.consume("a", 1000.0)
    assert q.remaining("a", 1000.0) == 0
    # AI 额度是 OASGate 全局共享，不再按账号独立
    assert not q.consume("b", 1000.0)


def test_failure_record_window():
    r = FailureRecord()
    r.add(0.0); r.add(10.0)
    assert r.count() == 2
    r.add(10_000.0)          # 超出窗口，旧记录被淘汰
    assert r.count() == 1


# ── 触发条件 ─────────────────────────────────────────────
def _ops(**kw):
    return AiOps(api_key="k", mode="report", **kw)


def test_no_trigger_below_threshold():
    o = _ops()
    o.record_failure("a", "NETWORK", 1000.0)
    ok, why = o.should_trigger("a", "NETWORK", 1001.0)
    assert not ok and "阈值" in why


def test_trigger_after_self_heal_failed():
    o = _ops()
    o.record_failure("a", "NETWORK", 1000.0)
    o.record_failure("a", "NETWORK", 1010.0)
    ok, why = o.should_trigger("a", "NETWORK", 1011.0)
    assert ok, why


def test_no_trigger_without_api_key():
    o = AiOps(api_key="", mode="auto")
    o.record_failure("a", "NETWORK", 1000.0)
    o.record_failure("a", "NETWORK", 1010.0)
    ok, why = o.should_trigger("a", "NETWORK", 1011.0)
    assert not ok and "未启用" in why


def test_cooldown_blocks_repeat():
    o = _ops()
    for t in (1000.0, 1010.0):
        o.record_failure("a", "NETWORK", t)
    assert o.should_trigger("a", "NETWORK", 1011.0)[0]
    o.mark_triggered("a", "NETWORK", 1011.0)
    ok, why = o.should_trigger("a", "NETWORK", 1020.0)
    assert not ok and "冷却" in why
    # 冷却结束后可再触发
    assert o.should_trigger("a", "NETWORK", 1011.0 + AI_COOLDOWN + 1)[0]


def test_quota_blocks_trigger():
    import time as _t
    now = _t.time()
    o = AiOps(api_key="k", mode="auto", daily_limit=1)
    for t in (now - 20, now - 10):
        o.record_failure("a", "NETWORK", t)
    assert o.consume_quota("a")          # 用真实时钟消耗（Quota 内部按当地日期分桶）
    ok, why = o.should_trigger("a", "NETWORK", now)
    assert not ok and "额度" in why, why


# ── 允许动作集合 ─────────────────────────────────────────
def test_allowed_intersects_executable():
    o = _ops()
    # view_screenshot 不可执行，必须被过滤掉
    got = o.allowed_actions({"code": "UNKNOWN_SCREEN",
                             "actions": ["view_screenshot", "skip", "rescan"]})
    assert got == ["skip"], got


def test_allowed_falls_back_to_contract():
    o = _ops()
    got = o.allowed_actions({"code": "EMULATOR_UNREACHABLE", "actions": []})
    assert got == ["adb_restart_game", "oas_restart", "skip"], got


def test_decide_without_key_fails_closed():
    o = AiOps(api_key="", mode="auto")
    d = o.decide({"code": "NETWORK"})
    assert not d.ok and "API key" in d.error


# ── prompt ──────────────────────────────────────────────
def test_prompt_contains_key_fields():
    p = build_prompt({"code": "NETWORK", "hint": "超时", "repeat": 3, "window_min": 10,
                      "task": "Orochi", "state": "NEEDS_HUMAN",
                      "recent_logs": ["a", "b"], "actions": ["retry"]})
    for frag in ("NETWORK", "超时", "3", "Orochi", "retry", "a"):
        assert frag in p, frag


if __name__ == "__main__":
    fns = [(k, v) for k, v in sorted(globals().items()) if k.startswith("test_")]
    for name, fn in fns:
        fn(); print(f"✓ {name}")
    print(f"\n{len(fns)} passed")
