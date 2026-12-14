from engine.ai_redact import redact


def test_redacts_common_secrets():
    raw = "key=sk-abcdefghijklmnop sc3key: sctp12345678 token=abc password=xyz"
    out = redact(raw)
    assert "sk-abcdef" not in out
    assert "sctp12345678" not in out
    assert "password=xyz" not in out
    assert "***" in out


def test_preserves_normal_text():
    assert redact("task AreaBoss failed") == "task AreaBoss failed"


if __name__ == "__main__":
    for fn in [v for k, v in sorted(globals().items()) if k.startswith("test_")]:
        fn()
        print(f"✓ {fn.__name__}")
    print("all ai_redact tests passed")
