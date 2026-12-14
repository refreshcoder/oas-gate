import json
from pathlib import Path
from engine import notifications


def _template():
    p = Path(__file__).resolve().parents[1] / "oas-templates" / "oasgate-template.json"
    return json.loads(p.read_text(encoding="utf-8"))


def test_template_is_sanitized():
    s = json.dumps(_template(), ensure_ascii=False)
    for bad in ("sc3key", "sctp", "MAVEL", "192.168.1.206"):
        assert bad not in s, bad
    d = _template()
    assert d["script"]["device"]["serial"] == ""
    assert d["script"]["error"]["notify_config"] == ""
    assert d["global_game"]["team_flow"]["transport"] == "TCP"
    assert d["kekkai_utilize"]["utilize_config"]["select_friend_list"] == "same_server"
    assert d["find_jade"]["find_jade_config"]["sup_account_count"] >= 1


def test_unicode_account_prefix():
    # 通知聚合里 [小号1] 这类中文前缀也必须能纠正账号归属
    assert "小号1" == notifications._hint_account("[小号1] websocket error", "LEVEL")


if __name__ == "__main__":
    for fn in [v for k, v in sorted(globals().items()) if k.startswith("test_")]:
        fn(); print(f"✓ {fn.__name__}")
    print("all template tests passed")
