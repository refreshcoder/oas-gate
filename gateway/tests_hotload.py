"""热加载：key -> OAS 路径映射 + 降级行为。"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from engine.hotload import split_key, _convert_underscore, infer_types, push_to_oas


def test_underscore_conversion_matches_oas():
    """必须与 OAS 的 convert_to_underscore 一致。"""
    assert _convert_underscore("CombatScreenshotInterval") == "combat_screenshot_interval"
    assert _convert_underscore("Serial") == "serial"
    assert _convert_underscore("already_snake") == "already_snake"
    assert _convert_underscore("Fleet1") == "fleet_1"


def test_alas_maps_to_script_task():
    """核实自 screenshot.py:159 —— config.script.optimization.x"""
    assert split_key("Alas.Optimization.CombatScreenshotInterval") == (
        "script", "optimization", "combat_screenshot_interval")
    assert split_key("Alas.Emulator.Serial") == ("script", "emulator", "serial")


def test_three_segment_generic():
    assert split_key("Main.Campaign.Event") == ("main", "campaign", "event")


def test_two_segment():
    assert split_key("Scheduler.NextRun") == ("scheduler", "scheduler", "next_run")


def test_bad_key():
    assert split_key("nonsense") is None


def test_infer_types():
    assert infer_types("switch") == "boolean"
    assert infer_types("number") == "number"
    assert infer_types("time") == "date_time"
    assert infer_types("select") == "string"
    assert infer_types(None) == "string"


def test_push_unreachable_falls_back():
    ok, msg = push_to_oas("http://127.0.0.1:9", "acc",
                          "Alas.Optimization.ScreenshotInterval", 1.0,
                          types="number", timeout=0.5)
    assert not ok and "连不上" in msg, msg


def test_push_rejects_bad_key():
    ok, msg = push_to_oas("http://127.0.0.1:9", "acc", "badkey", 1)
    assert not ok and "格式" in msg, msg


def test_push_uses_root_path():
    """OAS 的 set-arg 路由在根路径（app.py 无 prefix）。

    曾经写成 `/api/script/...`，对真实 OAS 稳定 404 —— 保存配置永远提示
    「引擎未连接」，还降级去写坏配置文件。
    """
    import http.server
    import threading

    seen = {}

    class H(http.server.BaseHTTPRequestHandler):
        def do_PUT(self):
            seen["path"] = self.path
            body = b"true"
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *a):
            pass

    srv = http.server.HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        ok, msg = push_to_oas(f"http://127.0.0.1:{srv.server_address[1]}", "LEVEL",
                              "Alas.Optimization.ScreenshotInterval", 0.3, types="number")
        assert ok, msg
        assert seen["path"].startswith(
            "/LEVEL/script/optimization/screenshot_interval/value?"), seen["path"]
    finally:
        srv.shutdown()


if __name__ == "__main__":
    fns = [(k, v) for k, v in sorted(globals().items()) if k.startswith("test_")]
    for name, fn in fns:
        fn(); print(f"✓ {name}")
    print(f"\n{len(fns)} passed")
