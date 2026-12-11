"""在 gateway 自己的容器里托管 OAS server（单容器 / 自持代码模式）。

这里起的是 **OAS 自己的 server.py**，保留 OASX 的调度/队列/HTTP API，
gateway 仍然通过 127.0.0.1:22267 和它通信；账号启停也走同一个 HTTP API。

为什么由 gateway 托管：
- 单容器部署里没有 docker，服务页的「重启 OAS」不能再操作容器；
- 由 gateway 持有 OAS server 子进程后，重启/更新 OAS 代码都能在面板完成，
  不需要挂 docker.sock。
"""
from __future__ import annotations

import os
import signal
import subprocess
import time
from pathlib import Path


class OasSupervisor:
    def __init__(self, root: str | Path, *, python: str = "python3",
                 host: str = "127.0.0.1", port: int = 22267,
                 accounts: list[str] | None = None, tap_dir: str | Path | None = None,
                 log_path: str | Path | None = None,
                 repo_url: str = "", repo_branch: str = "local-patches"):
        self.root = Path(root)
        self.python = python
        self.host = host
        self.port = port
        self.accounts = accounts or ["LEVEL", "MAVEL"]
        self.tap_dir = Path(tap_dir) if tap_dir else None
        self.log_path = Path(log_path) if log_path else self.root / "log" / "oas-server.log"
        self.repo_url = repo_url
        self.repo_branch = repo_branch
        self._proc: subprocess.Popen | None = None
        self._started_at: float = 0.0
        self._log = None

    # ---------- 代码自持 ----------
    def ensure_code(self) -> tuple[bool, str]:
        if (self.root / "server.py").exists():
            return True, "ok"
        if not self.repo_url:
            return False, f"OAS 代码不存在：{self.root}（设置 OAS_REPO_URL 可自动 clone）"
        self.root.mkdir(parents=True, exist_ok=True)
        if any(self.root.iterdir()):
            return False, f"{self.root} 非空但不是 OAS 仓库"
        args = ["git", "clone", "--branch", self.repo_branch, "--depth", "1",
                self.repo_url, str(self.root)]
        p = subprocess.run(args, capture_output=True, text=True, timeout=300)
        if p.returncode != 0:
            return False, (p.stderr or "git clone 失败")[-400:]
        return True, "cloned"

    # ---------- 生命周期 ----------
    def status(self) -> dict:
        running = bool(self._proc and self._proc.poll() is None)
        return {
            "ok": running,
            "status": "running" if running else ("exited" if self._proc else "stopped"),
            "pid": self._proc.pid if self._proc else None,
            "started_at": self._started_at,
            "uptime_s": int(time.time() - self._started_at) if running and self._started_at else 0,
            "supervised": True,
            "root": str(self.root),
        }

    def _env(self) -> dict:
        env = dict(os.environ)
        env.setdefault("TZ", "Asia/Shanghai")
        env["OAS_TAP"] = "1"
        if self.tap_dir:
            old = env.get("PYTHONPATH") or ""
            env["PYTHONPATH"] = str(self.tap_dir) + ((":" + old) if old else "")
        return env

    def start(self) -> tuple[bool, str]:
        if self._proc and self._proc.poll() is None:
            return True, "already running"
        ok, msg = self.ensure_code()
        if not ok:
            return False, msg
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        self._log = self.log_path.open("ab")
        args = [self.python, "server.py", "--host", self.host, "--port", str(self.port),
                "--run", *self.accounts]
        try:
            self._proc = subprocess.Popen(args, cwd=str(self.root), env=self._env(),
                                          stdout=self._log, stderr=subprocess.STDOUT,
                                          stdin=subprocess.DEVNULL, start_new_session=True)
        except Exception as e:  # noqa: BLE001
            return False, f"启动 OAS server 失败：{type(e).__name__}: {e}"
        self._started_at = time.time()
        return True, f"pid={self._proc.pid}"

    def stop(self, timeout: float = 15.0) -> tuple[bool, str]:
        if not self._proc or self._proc.poll() is not None:
            self._proc = None
            return True, "not running"
        try:
            os.killpg(os.getpgid(self._proc.pid), signal.SIGTERM)
        except Exception:  # noqa: BLE001
            try:
                self._proc.terminate()
            except Exception:  # noqa: BLE001
                pass
        end = time.time() + timeout
        while time.time() < end and self._proc.poll() is None:
            time.sleep(0.3)
        if self._proc.poll() is None:
            try:
                os.killpg(os.getpgid(self._proc.pid), signal.SIGKILL)
            except Exception:  # noqa: BLE001
                pass
        code = self._proc.poll()
        self._proc = None
        return True, f"stopped (exit={code})"

    def restart(self) -> tuple[bool, str]:
        self.stop()
        return self.start()

    def wait_ready(self, timeout: float = 30.0) -> bool:
        """等 OAS HTTP 起来；只用于启动时刷新能力探测。"""
        import urllib.request
        host = "127.0.0.1" if self.host in ("0.0.0.0", "") else self.host
        url = f"http://{host}:{self.port}/script_menu"
        deadline = time.time() + timeout
        while time.time() < deadline:
            if not (self._proc and self._proc.poll() is None):
                return False
            try:
                with urllib.request.urlopen(url, timeout=2) as r:
                    if r.status < 500:
                        return True
            except Exception:  # noqa: BLE001
                pass
            time.sleep(0.5)
        return False

    def log_tail(self, lines: int = 160) -> list[str]:
        try:
            data = self.log_path.read_text(encoding="utf-8", errors="replace").splitlines()
            return data[-max(1, lines):]
        except Exception:  # noqa: BLE001
            return []

    def shutdown(self) -> None:
        self.stop()
        if self._log:
            try:
                self._log.close()
            except Exception:  # noqa: BLE001
                pass
