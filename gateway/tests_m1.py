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


if __name__ == "__main__":
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for f in fns:
        f()
        print(f"✓ {f.__name__}")
    print(f"\n{len(fns)} passed")
