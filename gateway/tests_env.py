"""环境探测：能力判定必须真实，不能瞎猜。"""
import sys, tempfile, os
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from engine import env_probe
from engine.env_probe import probe, reset_cache, _resolve_python

OAS = Path(__file__).resolve().parents[1] / "vendor" / "oas"


def test_no_oas_root_means_no_capabilities():
    reset_cache()
    r = probe(None, "python3", "", None)
    assert r["capabilities"] == []
    assert "OAS_ROOT" in r["checks"]["process"]["reason"]


def test_host_python_lacks_oas_deps():
    """本机 python3 没有 rich/cv2，必须如实探测为不可用。"""
    reset_cache()
    r = probe(str(OAS), "python3", "", None)
    assert r["checks"]["process"]["ok"] is False
    reason = r["checks"]["process"]["reason"]
    assert "依赖" in reason or "无法加载" in reason, reason
    assert "process" not in r["capabilities"]


def test_missing_interpreter():
    reset_cache()
    r = probe(str(OAS), "definitely-not-a-python", "", None)
    assert r["checks"]["process"]["ok"] is False
    assert "不存在" in r["checks"]["process"]["reason"]


def test_config_dir_write_and_screenshot():
    with tempfile.TemporaryDirectory() as d:
        root = Path(d)
        (root / "script.py").write_text("# x")
        (root / "config").mkdir()
        reset_cache()
        r = probe(str(root), "python3", "", None)
        assert r["capabilities"].count("config_write") == 1
        assert "screenshot" in r["capabilities"]
        assert "accounts_create" in r["capabilities"]


def test_no_config_dir():
    with tempfile.TemporaryDirectory() as d:
        root = Path(d)
        (root / "script.py").write_text("# x")
        reset_cache()
        r = probe(str(root), "python3", "", None)
        assert r["checks"]["config_write"]["ok"] is False
        assert "config" in r["checks"]["config_write"]["reason"]


def test_hotload_off_without_server():
    reset_cache()
    r = probe(str(OAS), "python3", "", None)
    assert r["checks"]["config_hotload"]["ok"] is False
    assert "OAS_SERVER_URL" in r["checks"]["config_hotload"]["reason"]


def test_hotload_unreachable():
    reset_cache()
    r = probe(str(OAS), "python3", "http://127.0.0.1:9", None)
    assert r["checks"]["config_hotload"]["ok"] is False
    assert "连不上" in r["checks"]["config_hotload"]["reason"]


def test_hotload_ok_when_root_is_404():
    """OAS 的 `/` 本来就是 404：探活必须打真实端点。

    曾经探 `/`，结果一个完全可用的 OASX 被报成「引擎未连接」（HTTPError）。
    """
    import http.server
    import threading

    class H(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200 if self.path == "/script_menu" else 404)
            self.end_headers()

        def log_message(self, *a):
            pass

    srv = http.server.HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        reset_cache()
        r = probe(str(OAS), "python3", f"http://127.0.0.1:{srv.server_address[1]}", None)
        assert r["checks"]["config_hotload"]["ok"] is True, r["checks"]["config_hotload"]
        assert "config_hotload" in r["capabilities"]
    finally:
        srv.shutdown()
        reset_cache()


def test_resolve_python_absolute():
    p = _resolve_python("python3")
    assert os.path.isabs(p), p


def test_cache_and_refresh():
    reset_cache()
    a = probe(str(OAS), "python3", "", None)
    b = probe(None, "python3", "", None)       # 走缓存，仍返回 a
    assert a is b or a == b
    reset_cache()
    c = probe(None, "python3", "", None)
    assert c["capabilities"] == []


if __name__ == "__main__":
    fns = [(k, v) for k, v in sorted(globals().items()) if k.startswith("test_")]
    for name, fn in fns:
        fn(); print(f"✓ {name}")
    print(f"\n{len(fns)} passed")
