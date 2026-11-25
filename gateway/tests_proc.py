"""执行面（proc.py）测试。

重点验证安全约束，用真实的 `sleep` 脚本代替 OAS：
- 重复启动被拒
- SIGTERM 能优雅停止
- 拒绝停止未运行的账号
- 熔断生效
- shutdown 不留孤儿
"""
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from engine.proc import ProcManager, MAX_FAILS, FAIL_COOLDOWN  # noqa: E402


def make_manager(tmp: Path) -> ProcManager:
    """构造一个把 script.py 换成「长睡眠」的 manager，避免依赖真实 OAS。"""
    (tmp / "script.py").write_text(
        "import signal, sys, time\n"
        "def h(s, f):\n    sys.exit(0)\n"
        "signal.signal(signal.SIGTERM, h)\n"
        "time.sleep(300)\n",
        encoding="utf-8",
    )
    m = ProcManager(oas_root=tmp, python=sys.executable)
    return m


def test_start_stop_cycle():
    with tempfile.TemporaryDirectory() as d:
        m = make_manager(Path(d))
        ok, msg = m.start("acc1")
        assert ok, msg
        assert m.is_running("acc1")
        assert m.pid_of("acc1")
        time.sleep(0.3)
        ok, msg = m.stop("acc1", grace=5)
        assert ok, msg
        assert not m.is_running("acc1"), "停止后不应再认为在运行"
        m.shutdown()


def test_double_start_rejected():
    with tempfile.TemporaryDirectory() as d:
        m = make_manager(Path(d))
        ok, _ = m.start("acc1")
        assert ok
        ok2, msg2 = m.start("acc1")
        assert not ok2 and "已在运行" in msg2, msg2
        m.stop("acc1", grace=5)
        m.shutdown()


def test_stop_not_running():
    with tempfile.TemporaryDirectory() as d:
        m = make_manager(Path(d))
        ok, msg = m.stop("ghost")
        assert not ok and "没有在运行" in msg, msg


def test_graceful_sigterm_first():
    """先发 SIGTERM；进程若自行退出，不应走到 SIGKILL。"""
    with tempfile.TemporaryDirectory() as d:
        m = make_manager(Path(d))
        ok, _ = m.start("acc1")
        assert ok
        time.sleep(0.3)
        t0 = time.monotonic()
        ok, msg = m.stop("acc1", grace=5)
        elapsed = time.monotonic() - t0
        assert ok and msg == "已停止", msg
        assert elapsed < 3, f"优雅退出应很快，实际 {elapsed:.1f}s"
        m.shutdown()


def test_missing_oas_root():
    with tempfile.TemporaryDirectory() as d:
        m = ProcManager(oas_root=Path(d) / "nope", python=sys.executable)
        ok, msg = m.start("acc1")
        assert not ok and "目录不完整" in msg, msg


def test_cooldown_after_repeated_failures():
    """连续启动失败达到阈值后进入冷却。"""
    with tempfile.TemporaryDirectory() as d:
        tmp = Path(d)
        (tmp / "script.py").write_text("raise SystemExit(1)\n", encoding="utf-8")
        m = ProcManager(oas_root=tmp, python=sys.executable)
        # 直接调用 _record_fail 模拟失败累计
        for _ in range(MAX_FAILS):
            m._record_fail("acc1")
        assert m.in_cooldown("acc1") > 0, "达到阈值应进入冷却"
        ok, msg = m.start("acc1")
        assert not ok and "冷却" in msg, msg


def test_shutdown_kills_all():
    with tempfile.TemporaryDirectory() as d:
        m = make_manager(Path(d))
        for a in ("a1", "a2"):
            ok, _ = m.start(a)
            assert ok
        pids = [m.pid_of(a) for a in ("a1", "a2")]
        assert all(pids)
        m.shutdown()
        time.sleep(0.5)
        for p in pids:
            assert not _alive(p), f"pid {p} 仍然存活（孤儿）"


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


if __name__ == "__main__":
    fns = [(k, v) for k, v in sorted(globals().items()) if k.startswith("test_")]
    for name, fn in fns:
        fn()
        print(f"✓ {name}")
    print(f"\n{len(fns)} passed")
