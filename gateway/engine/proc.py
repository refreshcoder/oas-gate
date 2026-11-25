"""OAS 脚本子进程管理（执行面）。

**边界：只保证「进程能起、能停、状态真实」。不碰模拟器、不碰游戏。**

安全约束（来自 TASKS.md 风险表 + 对 OAS 源码的核实）：

1. **绝不同时起两个同账号进程** —— OAS 的 `instance_guard.py` 用
   `log/.queue_state.json` + FileLock 协调多实例；我们启动前先探活，
   已有进程则拒绝（409），不绕过守卫。
2. **停止绝不直接 kill -9** —— 先 SIGTERM（OAS 有 signal handler 做收尾：
   关 log pipe、关 queue、sys.exit(0)），等待 GRACE 秒后才升级到 SIGKILL。
3. **子进程进程组隔离** —— `start_new_session=True`，保证能整组清理，
   不会留下孤儿 adb 进程霸占模拟器。
4. **熔断** —— 同一账号连续启动失败超过 MAX_FAILS 次就冷却，
   避免「启动→崩溃→重启」风暴。
5. **工作目录固定** 到 OAS 根目录 —— `module/logger.py:59` 会
   `os.chdir` 到 `../`，但子进程初始 cwd 也必须正确，否则 `log/` 落错位置。

进程状态以子进程真实存活为准，不靠记忆。
"""
from __future__ import annotations

import os
import signal
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path

GRACE_SECONDS = 10.0      # SIGTERM 后等待收尾的时间
MAX_FAILS = 3             # 连续失败熔断阈值
FAIL_COOLDOWN = 120.0     # 熔断冷却时间


@dataclass
class ProcInfo:
    account: str
    pid: int
    started_at: float
    proc: subprocess.Popen | None = None


@dataclass
class ProcManager:
    """管理 OAS 脚本子进程。线程/协程安全由调用方保证（单事件循环）。"""
    oas_root: Path
    python: str = field(default_factory=lambda: "python3")
    _procs: dict[str, ProcInfo] = field(default_factory=dict)
    _fails: dict[str, int] = field(default_factory=dict)
    _cooldown_until: dict[str, float] = field(default_factory=dict)
    _ready: dict[str, float] = field(default_factory=dict)
    _last_exit: dict[str, int | None] = field(default_factory=dict)
    """启动用的 wrapper 路径（见 engine/oas_runner.py）
       为什么不用 script.py：它的 __main__ 写死了 Script("oas1")，
       命令行传入的账号名会被忽略，导致事件挂到错误账号下。"""
    _runner: Path = field(default_factory=lambda: Path(__file__).with_name("oas_runner.py"))
    _tap_dir: Path | None = None

    def __post_init__(self):
        self.oas_root = Path(self.oas_root).resolve()
        # oas-tap 位置探测（按优先级）：
        #   1) 显式 OAS_TAP_DIR
        #   2) 本文件所在仓库的 oas-tap/（gateway/engine/proc.py -> ../../oas-tap）
        #   3) oas_root 的同级 / 上两级（兼容 vendor/oas 布局外的临时目录）
        cands = []
        if env_tap := os.environ.get("OAS_TAP_DIR"):
            cands.append(Path(env_tap))
        cands.append(Path(__file__).resolve().parents[2] / "oas-tap")
        cands.append(self.oas_root.parent / "oas-tap")
        cands.append(self.oas_root.parent.parent / "oas-tap")
        self._tap_dir = next(
            (c for c in cands if (c / "sitecustomize.py").exists()), None
        )

    # ---------- 查询 ----------
    def is_running(self, account: str) -> bool:
        info = self._procs.get(account)
        if not info:
            return False
        if info.proc is not None and info.proc.poll() is None:
            return True
        # 进程已退出：**记录退出码**再清理，否则观察者拿不到失败原因
        # （曾导致「进程秒退」时 action.result 永远不发）
        self._last_exit[account] = info.proc.poll() if info.proc is not None else None
        self._procs.pop(account, None)
        return False

    def pid_of(self, account: str) -> int | None:
        info = self._procs.get(account)
        return info.pid if info and self.is_running(account) else None

    def in_cooldown(self, account: str) -> float:
        left = self._cooldown_until.get(account, 0.0) - time.monotonic()
        return max(0.0, left)

    def running_accounts(self) -> list[str]:
        return [a for a in list(self._procs) if self.is_running(a)]

    # ---------- 启动 ----------
    def start(self, account: str) -> tuple[bool, str]:
        """返回 (ok, message)。ok=False 时 message 是给用户看的原因。"""
        if self.is_running(account):
            return False, "该账号已在运行"
        cd = self.in_cooldown(account)
        if cd > 0:
            return False, f"该账号连续启动失败，冷却中（还剩 {cd:.0f} 秒）"

        if not (self.oas_root / "script.py").exists():
            return False, f"OAS 目录不完整：{self.oas_root}"
        if not self._runner.exists():
            return False, f"缺少启动入口：{self._runner}"

        env = dict(os.environ)
        env["OAS_ACCOUNT"] = account
        if self._tap_dir:
            env["PYTHONPATH"] = os.pathsep.join(
                [str(self._tap_dir)] + ([env["PYTHONPATH"]] if env.get("PYTHONPATH") else [])
            )
        env.setdefault("OAS_TAP", "1")

        try:
            proc = subprocess.Popen(
                [self.python, str(self._runner), account],
                cwd=str(self.oas_root),
                env=env,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                # 独立进程组：停止时可整组清理，避免留下 adb 孤儿
                start_new_session=True,
            )
        except Exception as e:  # noqa: BLE001
            self._record_fail(account)
            return False, f"启动失败：{e}"

        self._last_exit.pop(account, None)
        self._procs[account] = ProcInfo(account=account, pid=proc.pid,
                                        started_at=time.monotonic(), proc=proc)
        return True, f"已启动（pid {proc.pid}）"

    # ---------- 停止 ----------
    def stop(self, account: str, grace: float = GRACE_SECONDS) -> tuple[bool, str]:
        """先 SIGTERM 让 OAS 自己收尾，超时才 SIGKILL。返回时进程已确定退出。"""
        info = self._procs.get(account)
        if not info or not self.is_running(account):
            return False, "该账号没有在运行"

        proc = info.proc
        assert proc is not None
        try:
            os.killpg(os.getpgid(proc.pid), signal.SIGTERM)
        except (ProcessLookupError, PermissionError):
            try:
                proc.terminate()
            except Exception:
                pass

        deadline = time.monotonic() + grace
        while time.monotonic() < deadline:
            if proc.poll() is not None:
                self._procs.pop(account, None)
                self._fails.pop(account, None)
                return True, "已停止"
            time.sleep(0.1)

        # 收尾超时，强制清理整个进程组
        try:
            os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            try:
                proc.kill()
            except Exception:
                pass
        try:
            proc.wait(timeout=5)
        except Exception:
            pass
        self._procs.pop(account, None)
        return True, "已强制停止（收尾超时）"

    # ---------- 内部 ----------
    def _record_fail(self, account: str):
        n = self._fails.get(account, 0) + 1
        self._fails[account] = n
        if n >= MAX_FAILS:
            self._cooldown_until[account] = time.monotonic() + FAIL_COOLDOWN
            self._fails[account] = 0

    def reap(self):
        """回收已退出的子进程记录（避免僵尸）。"""
        for acc in list(self._procs):
            info = self._procs[acc]
            if info.proc is not None and info.proc.poll() is not None:
                self._procs.pop(acc, None)

    def exit_code(self, account: str) -> int | None:
        """若进程在启动后自行退出，返回退出码；仍在运行或从未启动返回 None。

        用于「启动后没等到任何事件就退出」这类失败——用户需要知道
        「进程起来了但随即挂了」，而不是一直显示「启动中」。
        """
        info = self._procs.get(account)
        if not info or info.proc is None:
            # 已被 is_running 清理，但退出码留在这里
            return self._last_exit.get(account)
        code = info.proc.poll()
        if code is None:
            return None
        self._last_exit[account] = code
        self._procs.pop(account, None)
        return code

    async def wait_ready(self, account: str, timeout: float = 15.0,
                         poll: float = 0.2, started_at: float | None = None) -> bool:
        """等待「引擎真正就绪」——判定依据是 tap 报出了状态/任务事件。

        只等进程存活是不够的：OAS 可能在 0.5 秒内因「连不上模拟器」退出，
        进程存活检查会误判成成功。

        返回 True 表示等到就绪；False 表示超时。
        """
        import asyncio
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if not self.is_running(account):
                return False          # 进程已退出，叫醒调用方
            if started_at is not None and self.marked_ready(account, started_at):
                return True
            await asyncio.sleep(poll)
        return False

    def marked_ready(self, account: str, started_at: float) -> bool:
        """就绪标记：由 on_tap_event 在收到关键事件时调用 mark_ready。

        用严格 `>`：未就绪时 `_ready` 不存在，不能因为 started_at 恰好是 0
        就误判成"已就绪"。
        """
        if account not in self._ready:
            return False
        return self._ready[account] > started_at

    def mark_ready(self, account: str):
        self._ready[account] = time.monotonic()

    def shutdown(self):
        """gateway 退出时停止所有子进程，避免孤儿霸占模拟器。"""
        for acc in self.running_accounts():
            try:
                self.stop(acc, grace=3.0)
            except Exception:
                pass
