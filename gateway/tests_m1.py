"""M1 命令层单测（幂等、处方去重、错误码）。不依赖网络。"""
import sys, time
sys.path.insert(0, '.')
from engine.commands import IdempotencyStore, ActionDeduper, IDEMPOTENCY_TTL, ACTION_DEDUP_TTL


def test_idempotency_replays_same_run_id():
    st = IdempotencyStore()
    a, new_a = st.get_or_create("k1")
    b, new_b = st.get_or_create("k1")
    assert a == b and new_a and not new_b


def test_idempotency_different_keys():
    st = IdempotencyStore()
    a, _ = st.get_or_create("k1")
    b, _ = st.get_or_create("k2")
    assert a != b


def test_idempotency_no_key_always_new():
    st = IdempotencyStore()
    a, _ = st.get_or_create(None)
    b, _ = st.get_or_create(None)
    assert a != b


def test_idempotency_ttl_expires():
    st = IdempotencyStore(ttl=0.01)
    a, _ = st.get_or_create("k")
    time.sleep(0.02)
    b, created = st.get_or_create("k")
    assert created and a != b


def test_action_dedup_within_window():
    d = ActionDeduper()
    assert d.seen("sp-1", "reconnect") is False   # 第一次不重复
    assert d.seen("sp-1", "reconnect") is True    # 10s 内重复
    assert d.seen("sp-2", "reconnect") is False   # 不同 span 不算重复


def test_action_dedup_expires():
    d = ActionDeduper(ttl=0.01)
    d.seen("sp", "retry")
    time.sleep(0.02)
    assert d.seen("sp", "retry") is False


def test_start_run_has_followup():
    """「开始」不能没有下文。

    回归防护：start_run 曾经只发 state.changed -> PREPARING，
    既没有 action.result 也没有后续状态迁移，界面永远停在「准备中」，
    正是 UI-SPEC §6.1 禁止的「点了没反应」。
    """
    import inspect, main
    src = inspect.getsource(main.start_run)
    # 两个分支（有/无进程管理）都必须有下文
    assert 'if PROC is not None:' in src, "start_run 需要按有无 PROC 分支"
    assert '_watch_action_result' in src, "有 PROC 时必须观察结果"
    assert '_fail_run' in src, "无 PROC 时必须如实告知失败"
    # watcher 里必须有 start 分支与状态迁移
    w = inspect.getsource(main._watch_action_result)
    assert 'how == "start"' in w, "watcher 需要处理 start"
    assert 'if act == "start"' in w, "watcher 需要为 start 迁移状态"


if __name__ == "__main__":
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for f in fns:
        f()
        print(f"✓ {f.__name__}")
    print(f"\n{len(fns)} passed")
