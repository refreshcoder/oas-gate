import json
from engine import error_trace


def test_source_does_not_trust_prefix_only():
    assert error_trace._source({"acc": "LEVEL"}, "[MAVEL] websocket error", "MAVEL") == "prefix"
    assert error_trace._source({"acc": "LEVEL"}, "ImageTruncated: x", "LEVEL") == "legacy"


def test_status_last_wins():
    ev = [
        {"type": "error", "data": {"code": "X", "fingerprint": "fp"}},
        {"type": "error.repair", "data": {"status": "repairing", "channel": "oas_restart"}},
        {"type": "error.handling", "data": {"stage": "fixed", "active": False, "progress": 1}},
    ]
    st, active = error_trace._status(ev)
    assert st == "fixed" and not active


if __name__ == "__main__":
    for fn in [v for k, v in sorted(globals().items()) if k.startswith("test_")]:
        fn(); print(f"✓ {fn.__name__}")
    print("all error_trace tests passed")
