"""两轮决策：何时带图 / 何时不带图 / 惰性加载。"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from engine.ai_vision import text_is_insufficient
from engine.ai_orchestrator import AiOps
from engine.ai_ops import parse_decision


# ── 判据 ──────────────────────────────────────────────
def test_text_sufficient_by_default():
    ok, why = text_is_insufficient(
        {"code": "NETWORK", "hint": "连接超时", "recent_logs": ["timeout"]}, False)
    assert not ok and why == "文本已足够"


def test_model_requests_image():
    ok, why = text_is_insufficient(
        {"code": "NETWORK", "hint": "x", "recent_logs": ["y"]}, True)
    assert ok and "模型请求图文" in why or "模型请求看图" in why


def test_unknown_screen_requires_image():
    """卡在不认识的界面——不看画面没法判断。"""
    ok, why = text_is_insufficient(
        {"code": "UNKNOWN_SCREEN", "hint": "无法识别当前页面", "recent_logs": ["x"]}, False)
    assert ok and "UNKNOWN_SCREEN" in why


def test_no_text_evidence():
    ok, why = text_is_insufficient({"code": "GAME_CRASHED", "hint": "", "recent_logs": []}, False)
    assert ok and "无可用线索" in why


def test_recognition_failure_hint():
    ok, why = text_is_insufficient(
        {"code": "X", "hint": "OCR 识别失败", "recent_logs": []}, False)
    assert ok and "识别困难" in why


# ── 两轮流程 ──────────────────────────────────────────
def _ops_with_calls(responses):
    """构造一个 AiOps，用假的 call_model 返回预设响应序列。"""
    import engine.ai_orchestrator as mod
    calls = []

    def fake_call(key, model, prompt, images=None, base_url=None, timeout=None):
        calls.append({"images": len(images or [])})
        return responses[len(calls) - 1]

    old = mod.call_model
    mod.call_model = fake_call
    o = AiOps(api_key="k", mode="report")
    return o, calls, lambda: setattr(mod, "call_model", old)


def test_no_image_when_text_enough():
    """文本足够时：只调一次，且 images_provider 不被调用。"""
    o, calls, restore = _ops_with_calls(['{"action":"oas_restart","reason":"网络问题","confidence":0.8}'])
    try:
        provider_called = []
        d = o.decide({"code": "NETWORK", "hint": "timeout", "recent_logs": ["x"], "actions": ["retry"]},
                     images_provider=lambda: (provider_called.append(1), [("image/png", "A")])[1])
        assert len(calls) == 1, calls
        assert calls[0]["images"] == 0
        assert not provider_called, "文本足够时不该读盘"
        assert d.ok and d.action == "oas_restart"
        assert d.meta["stage"] == "text"
    finally:
        restore()


def test_image_when_model_requests():
    """模型要图：第二次调用带图。"""
    o, calls, restore = _ops_with_calls([
        '{"action":null,"reason":"看不清界面","confidence":0.2,"need_image":true}',
        '{"action":"skip","reason":"卡在报错弹窗","confidence":0.9}',
    ])
    try:
        d = o.decide({"code": "X", "hint": "x", "recent_logs": ["y"], "actions": ["skip"]},
                     images_provider=lambda: [("image/png", "A")])
        assert len(calls) == 2, calls
        assert calls[0]["images"] == 0 and calls[1]["images"] == 1
        assert d.ok and d.action == "skip"
        assert d.meta["stage"] == "vision"
    finally:
        restore()


def test_image_when_unknown_screen_even_if_model_declines():
    """模型没主动要图，但 UNKNOWN_SCREEN 仍然进第二轮。"""
    o, calls, restore = _ops_with_calls([
        '{"action":null,"reason":"不确定","confidence":0.1}',
        '{"action":"skip","reason":"未知界面","confidence":0.7}',
    ])
    try:
        d = o.decide({"code": "UNKNOWN_SCREEN", "hint": "看不清", "recent_logs": ["x"],
                      "actions": ["skip"]},
                     images_provider=lambda: [("image/png", "A")])
        assert len(calls) == 2
        assert d.meta["stage"] == "vision"
    finally:
        restore()


def test_no_images_available_falls_back():
    """需要图但没截图：退回第一轮结论。"""
    o, calls, restore = _ops_with_calls([
        '{"action":null,"reason":"看不清","confidence":0.1,"need_image":true}',
    ])
    try:
        d = o.decide({"code": "X", "hint": "x", "recent_logs": ["y"], "actions": ["skip"]},
                     images_provider=lambda: [])
        assert len(calls) == 1, "没有图就不该发起第二轮"
        assert d.meta["stage"] == "text"
        assert "没有可用截图" in d.meta["vision_reason"]
    finally:
        restore()


def test_second_round_failure_returns_first():
    """第二轮（带图）调用失败时，退回第一轮的结论。"""
    import engine.ai_orchestrator as mod
    n = {"i": 0}

    def flaky(key, model, prompt, images=None, base_url=None, timeout=None):
        n["i"] += 1
        if n["i"] == 1:
            return '{"action":null,"reason":"看不清","confidence":0.1,"need_image":true}'
        raise RuntimeError("看图接口挂了")     # 第二轮：带图和降级都抛错

    old = mod.call_model
    mod.call_model = flaky
    try:
        o = AiOps(api_key="k", mode="report")
        d = o.decide({"code": "X", "hint": "x", "recent_logs": ["y"], "actions": ["skip"]},
                     images_provider=lambda: [("image/png", "A")])
        assert n["i"] >= 2, n
        assert d.meta.get("stage") == "text", d.meta
        assert "看图调用失败" in d.meta.get("vision_reason", ""), d.meta
    finally:
        mod.call_model = old


def test_parse_need_image():
    d = parse_decision('{"action":null,"need_image":true,"reason":"要图"}', ["skip"])
    assert d.need_image is True and not d.ok
    d2 = parse_decision('{"action":"skip","need_image":false,"reason":"够了"}', ["skip"])
    assert d2.need_image is False and d2.ok


if __name__ == "__main__":
    fns = [(k, v) for k, v in sorted(globals().items()) if k.startswith("test_")]
    for name, fn in fns:
        fn(); print(f"✓ {name}")
    print(f"\n{len(fns)} passed")
