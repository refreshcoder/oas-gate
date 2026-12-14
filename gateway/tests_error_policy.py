from engine import error_policy as P


def test_classify():
    assert P.classify("GAME_CRASHED", "GameStuckError: Wait too long") == "game"
    assert P.classify("UNKNOWN_SCREEN", "Game page unknown") == "game"
    assert P.classify("HUMAN_TAKEOVER", "Task `AreaBoss` failed 3 or more times") == "oas"
    assert P.classify("NETWORK", "ReadTimeout: ...") == "network"
    assert P.classify("CONFIG_INVALID", "bad value") == "oas"


def test_fingerprint_stable():
    a = P.fingerprint("NETWORK", "ReadTimeout: HTTPConnectionPool(host='127.0.0.1', port=20894): Read timed out. (read timeout=3)")
    b = P.fingerprint("NETWORK", "ReadTimeout: HTTPConnectionPool(host='127.0.0.1', port=22267): Read timed out. (read timeout=3)")
    assert a == b
    assert P.repair_channel("game") == "adb_restart_game"
    assert P.repair_channel("oas") == "oas_restart"


if __name__ == "__main__":
    for fn in [v for k, v in sorted(globals().items()) if k.startswith("test_")]:
        fn()
        print(f"✓ {fn.__name__}")
    print("all error_policy tests passed")
