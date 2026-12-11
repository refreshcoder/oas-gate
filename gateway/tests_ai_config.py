"""AI 托管配置：环境变量兜底、面板落盘、接口只回掩码。

以前 AI 只能靠 `AI_API_KEY` 打开，面板里没有任何入口；这个文件守住
「面板能改、但绝不把 key 回传给浏览器」这条线。
"""
import json
import os
import stat
import sys
import tempfile
from pathlib import Path

TMP = Path(tempfile.mkdtemp())
os.environ["AI_SETTINGS_FILE"] = str(TMP / "ai-settings.json")
os.environ["AI_API_KEY"] = "sk-env-1234567890"
os.environ["AI_MODE"] = "report"
os.environ["AI_MODEL"] = "env-model"
os.environ.pop("AI_BASE_URL", None)
os.environ.pop("AI_DAILY_LIMIT", None)

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from engine import ai_config  # noqa: E402


def _reset_file():
    p = ai_config.settings_path()
    if p.exists():
        p.unlink()


def test_defaults_come_from_env():
    _reset_file()
    cfg = ai_config.load()
    assert cfg["api_key"] == "sk-env-1234567890"
    assert cfg["model"] == "env-model"
    assert cfg["mode"] == "report"
    assert ai_config.public(cfg)["key_set"] is True


def test_public_never_leaks_key():
    _reset_file()
    pub = ai_config.public()
    assert "api_key" not in pub
    assert pub["key_hint"] == "…7890"
    assert json.dumps(pub).find("sk-env") == -1


def test_save_persists_and_file_overrides_env():
    _reset_file()
    cfg = ai_config.save({"mode": "auto", "daily_limit": 5, "model": "deepseek-reasoner"})
    assert cfg["mode"] == "auto" and cfg["daily_limit"] == 5
    data = json.loads(ai_config.settings_path().read_text(encoding="utf-8"))
    assert data["mode"] == "auto" and data["model"] == "deepseek-reasoner"
    # 文件优先于环境变量
    os.environ["AI_MODEL"] = "changed-env"
    assert ai_config.load()["model"] == "deepseek-reasoner"
    os.environ["AI_MODEL"] = "env-model"


def test_settings_file_is_0600():
    _reset_file()
    ai_config.save({"api_key": "sk-test-abcdefgh"})
    mode = stat.S_IMODE(ai_config.settings_path().stat().st_mode)
    assert mode == 0o600, oct(mode)


def test_clear_key_disables():
    _reset_file()
    cfg = ai_config.save({"api_key": ""})
    assert ai_config.public(cfg)["enabled"] is False
    assert ai_config.public(cfg)["key_set"] is False


def test_save_falls_back_when_replace_cross_device():
    """单文件 bind mount 下 os.replace 会 EXDEV；必须退化为直接覆盖。"""
    from unittest.mock import patch
    _reset_file()
    with patch("engine.ai_config.os.replace", side_effect=OSError(18, "Invalid cross-device link")):
        cfg = ai_config.save({"daily_limit": 7})
    assert cfg["daily_limit"] == 7
    assert json.loads(ai_config.settings_path().read_text(encoding="utf-8"))["daily_limit"] == 7
    assert not ai_config.settings_path().with_suffix(".json.tmp").exists()


def test_validate_rejects_bad_values():
    for patch in ({"mode": "yolo"}, {"daily_limit": 0}, {"daily_limit": "abc"},
                  {"base_url": "ftp://x"}, {"model": "  "}):
        try:
            ai_config.validate(patch)
        except ValueError:
            continue
        raise AssertionError(f"应拒绝：{patch}")


def test_save_does_not_drop_unspecified_fields():
    _reset_file()
    ai_config.save({"api_key": "sk-keep-me-123456"})
    cfg = ai_config.save({"mode": "auto"})
    assert cfg["api_key"] == "sk-keep-me-123456"
    assert cfg["mode"] == "auto"


# ── HTTP 入口（面板真正调的那两个）──────────────────────────────

def test_endpoints():
    _reset_file()
    from fastapi.testclient import TestClient
    import main

    c = TestClient(main.app)
    r = c.get("/api/ai")
    assert r.status_code == 200, r.text
    body = r.json()
    assert set(("enabled", "mode", "model", "daily_limit", "key_set", "key_hint",
                "trigger", "accounts")) <= set(body)
    assert body["key_set"] is True

    r = c.put("/api/ai", json={"mode": "auto", "daily_limit": 3})
    assert r.status_code == 200, r.text
    assert r.json()["mode"] == "auto"
    assert main.AI.mode == "auto"            # 热更新，不用重启
    assert main.AI.quota.daily_limit == 3

    r = c.put("/api/ai", json={"mode": "nope"})
    assert r.status_code == 400

    r = c.put("/api/ai", json={"api_key": "sk-from-panel-9999"})
    assert r.status_code == 200
    assert r.json()["key_hint"] == "…9999"
    assert "sk-from-panel" not in r.text


if __name__ == "__main__":
    fns = [(k, v) for k, v in sorted(globals().items()) if k.startswith("test_")]
    for name, fn in fns:
        fn()
        print(f"✓ {name}")
    print(f"\n{len(fns)} passed")
