"""OAS supervisor 生命周期测试：用假 server.py，不依赖 OAS/模拟器。"""
import os
import socket
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.setdefault("OAS_TZ", "Asia/Shanghai")

from engine.oas_supervisor import OasSupervisor  # noqa: E402

TMP = Path(tempfile.mkdtemp())


def _free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def _make_fake_root() -> Path:
    root = TMP / "oas"
    root.mkdir(exist_ok=True)
    (root / "log").mkdir(exist_ok=True)
    (root / "server.py").write_text(
        "import time, sys\n"
        "print('fake oas server', flush=True)\n"
        "while True:\n"
        "    time.sleep(1)\n",
        encoding="utf-8",
    )
    return root


def test_lifecycle():
    root = _make_fake_root()
    port = _free_port()
    sup = OasSupervisor(root, python=sys.executable, port=port, accounts=["X"],
                        log_path=root / "log" / "server.log")
    ok, msg = sup.start()
    assert ok, msg
    time.sleep(0.8)
    st = sup.status()
    assert st["ok"] and st["status"] == "running", st
    assert st["pid"] and st["pid"] > 0

    ok, msg = sup.restart()
    assert ok, msg
    time.sleep(0.8)
    assert sup.status()["ok"]
    assert any("fake oas server" in line for line in sup.log_tail(10))

    ok, msg = sup.stop()
    assert ok, msg
    st = sup.status()
    assert not st["ok"] and st["status"] in ("stopped", "exited"), st


def test_missing_code():
    empty = TMP / "empty"
    empty.mkdir(exist_ok=True)
    sup = OasSupervisor(empty, python=sys.executable, port=_free_port())
    ok, msg = sup.start()
    assert not ok and "OAS 代码不存在" in msg, (ok, msg)


if __name__ == "__main__":
    fns = [(k, v) for k, v in sorted(globals().items()) if k.startswith("test_")]
    for name, fn in fns:
        fn()
        print(f"✓ {name}")
    print(f"\n{len(fns)} passed")
