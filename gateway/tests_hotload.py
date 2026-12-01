"""OAS 客户端：set-arg 的路径/编码 + 键拆分。

真实路由（module/server/app.py 无 prefix）：PUT /{acc}/{task}/{group}/{arg}/value
"""
import http.server
import json
import sys
import threading
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from engine.hotload import fetch_args, fetch_menu, set_arg, split_key


def test_split_key():
    assert split_key("orochi.scheduler.enable") == ("orochi", "scheduler", "enable")
    assert split_key("script.optimization.screenshot_interval") == (
        "script", "optimization", "screenshot_interval")
    assert split_key("bad") is None
    assert split_key("a.b") is None


class _Srv:
    """最小 HTTP 桩：记录请求，按 body 返回。"""

    def __init__(self, body=b"true", status=200, payload=None):
        self.calls = []
        self.body = body
        self.status = status
        self.payload = payload
        outer = self

        class H(http.server.BaseHTTPRequestHandler):
            def do_PUT(self):
                outer.calls.append(("PUT", self.path, self.rfile.read(
                    int(self.headers.get("Content-Length") or 0))))
                self.send_response(outer.status)
                self.send_header("Content-Length", str(len(outer.body)))
                self.end_headers()
                self.wfile.write(outer.body)

            def do_GET(self):
                outer.calls.append(("GET", self.path, b""))
                body = json.dumps(outer.payload).encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *a):
                pass

        self.srv = http.server.HTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.base = f"http://127.0.0.1:{self.srv.server_address[1]}"

    def close(self):
        self.srv.shutdown()


def test_set_arg_uses_root_path_and_types():
    s = _Srv()
    try:
        ok, msg = set_arg(s.base, "LEVEL", "orochi", "scheduler", "enable", True,
                          types="boolean")
        assert ok, msg
        method, path, _ = s.calls[-1]
        assert method == "PUT"
        # 不带 /api，也没有字面的 script 段
        assert path.startswith("/LEVEL/orochi/scheduler/enable/value?"), path
        assert "types=boolean" in path and "value=true" in path, path
    finally:
        s.close()


def test_set_arg_urlencodes_time_delta():
    """time_delta 的 "01 00:00:00" 带空格，必须编码，否则 OAS 解析成两个参数。"""
    s = _Srv()
    try:
        ok, msg = set_arg(s.base, "LEVEL", "orochi", "orochi_config",
                          "success_interval", "01 00:00:00", types="time_delta")
        assert ok, msg
        path = s.calls[-1][1]
        assert "value=01+00%3A00%3A00" in path, path
    finally:
        s.close()


def test_set_arg_false_body_is_failure():
    """OAS 对不存在的字段返回 200 + false，必须当失败。"""
    s = _Srv(body=b"false")
    try:
        ok, msg = set_arg(s.base, "LEVEL", "no", "such", "field", 1)
        assert not ok and "false" in msg, msg
    finally:
        s.close()


def test_set_arg_unreachable():
    ok, msg = set_arg("http://127.0.0.1:9", "LEVEL", "a", "b", "c", 1, timeout=0.3)
    assert not ok and msg.startswith("连不上 OAS"), msg


def test_fetch_menu_and_args():
    s = _Srv(payload={"Daily Task": ["Orochi"]})
    try:
        ok, menu = fetch_menu(s.base)
        assert ok and menu["Daily Task"] == ["Orochi"], (ok, menu)
        assert s.calls[-1][1] == "/script_menu"
        ok, args = fetch_args(s.base, "LEVEL", "Orochi")
        assert ok and args["Daily Task"] == ["Orochi"]
        assert s.calls[-1][1] == "/LEVEL/Orochi/args", s.calls[-1][1]
    finally:
        s.close()


def test_fetch_unreachable():
    ok, msg = fetch_menu("http://127.0.0.1:9", timeout=0.3)
    assert not ok and msg.startswith("连不上 OAS"), msg


if __name__ == "__main__":
    fns = [(k, v) for k, v in sorted(globals().items()) if k.startswith("test_")]
    for name, fn in fns:
        fn(); print(f"✓ {name}")
    print(f"\n{len(fns)} passed")
