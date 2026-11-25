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
    """构造一个「长睡眠」的假 OAS。

    注意：`proc.PROCMANAGER` 启动的是 **oas_runner.py**，它从 OAS 根目录
    `import module.server.script_process`。所以这里搭一个**最小的假 OAS 树**，
    让 runner 能跑通，并记录它收到的账号名——这样测试才真正覆盖启动路径，
    而不是只测 subprocess 起没起来。
    """
    (tmp / "script.py").write_text("# placeholder\n", encoding="utf-8")

    # 假 module.server.script_process.func
    mod = tmp / "module" / "server"
    mod.mkdir(parents=True, exist_ok=True)
    (tmp / "module" / "__init__.py").write_text("", encoding="utf-8")
    (mod / "__init__.py").write_text("", encoding="utf-8")
    (mod / "script_process.py").write_text(
        "import os, signal, sys, time\n"
        "def func(config, state_queue, log_pipe_in):\n"
        "    def h(s, f):\n"
        "        with open(os.path.join(os.getcwd(), 'got_account.txt'), 'a') as fp:\n"
        "            fp.write(config + chr(10))\n"
        "        sys.exit(0)\n"
        "    signal.signal(signal.SIGTERM, h)\n"
        "    # 立刻记录一次，证明账号名传进来了\n"
        "    with open(os.path.join(os.getcwd(), 'got_account.txt'), 'a') as fp:\n"
        "        fp.write(config + chr(10))\n"
        "    time.sleep(300)\n",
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


def test_runner_receives_correct_account():
    """核心验证：runner 必须把**传入的账号名**交给 OAS。

    背景：`vendor/oas/script.py` 的 __main__ 写死 `Script("oas1")`，
    直接 `python script.py <acc>` 会跑错账号。改用 oas_runner.py 后
    账号名经 func(config=...) 传入，这里断言它真的到达了。
    """
    with tempfile.TemporaryDirectory() as d:
        tmp = Path(d)
        m = make_manager(tmp)
        ok, msg = m.start("xiaoB")
        assert ok, msg
        time.sleep(0.8)
        got = (tmp / "got_account.txt").read_text(encoding="utf-8").split()
        assert got and got[0] == "xiaoB", f"runner 收到的账号不对：{got}"
        m.stop("xiaoB", grace=5)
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


def test_exit_code_preserved_after_cleanup():
    """进程秒退时，退出码必须能在 is_running 清理后仍读到。

    曾导致 action.result 永远不发（观察者拿不到失败原因）。
    """
    with tempfile.TemporaryDirectory() as d:
        tmp = Path(d)
        (tmp / "script.py").write_text("import sys; sys.exit(7)\n", encoding="utf-8")
        m = ProcManager(oas_root=tmp, python=sys.executable)
        ok, _ = m.start("acc1")
        assert ok
        time.sleep(0.8)
        assert m.is_running("acc1") is False      # 已退出，记录被清理
        assert m.exit_code("acc1") == 7, m.exit_code("acc1")


def test_exit_code_cleared_on_restart():
    with tempfile.TemporaryDirectory() as d:
        m = make_manager(Path(d))
        m._last_exit["acc1"] = 9
        ok, _ = m.start("acc1")
        assert ok
        assert m.exit_code("acc1") is None, "重新启动后应清掉旧退出码"
        m.stop("acc1", grace=5)
        m.shutdown()


def test_ready_marking():
    with tempfile.TemporaryDirectory() as d:
        m = make_manager(Path(d))
        assert not m.marked_ready("a", 0.0)
        m.mark_ready("a")
        assert m.marked_ready("a", 0.0)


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
