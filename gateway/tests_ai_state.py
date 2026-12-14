import tempfile
from pathlib import Path
from engine import ai_state


def test_persistence_roundtrip():
    old = ai_state.DB
    with tempfile.TemporaryDirectory() as d:
        ai_state.DB = Path(d) / "ai.db"
        try:
            assert ai_state.record_failure("A", "fp", 600, now=1000.0) == 1
            assert ai_state.record_failure("A", "fp", 600, now=1010.0) == 2
            assert ai_state.count_failures("A", "fp", 600, now=1011.0) == 2
            ai_state.mark_trigger("A", "fp", 1011.0)
            assert ai_state.last_trigger("A", "fp") == 1011.0
            assert ai_state.consume_quota(2, now=1011.0)
            assert ai_state.consume_quota(2, now=1011.0)
            assert not ai_state.consume_quota(2, now=1011.0)
            assert ai_state.quota_used(1011.0) == 2
            ai_state.record_decision(acc="A", code="X", fingerprint="fp", action="oas_restart",
                                     confidence=0.9, mode="auto", executed=True, result="ok")
            assert ai_state.recent_decisions(1)[0]["action"] == "oas_restart"
        finally:
            ai_state.DB = old


if __name__ == "__main__":
    for fn in [v for k, v in sorted(globals().items()) if k.startswith("test_")]:
        fn()
        print(f"✓ {fn.__name__}")
    print("all ai_state tests passed")
