"""oas_tap.emitter — 事件信封 + seq 分配 + NDJSON 原子落盘。

多进程安全：
- 每个进程写**自己的文件**（`<acc>/<date>.<pid>.ndjson`），避免交错写；
- seq 用 `fcntl`/`msvcrt` 文件锁 + 共享计数器文件分配，保证同账号全进程单调递增；
- Windows 无 fcntl，用 msvcrt.locking 兜底；两者都失败时退化为「文件内全局扫描」，仅损失性能不损失正确性。
"""
from __future__ import annotations

import json
import os
import time
import uuid
from datetime import datetime
from pathlib import Path

V = 1
GLOBAL_ACC = "__oas__"

_IS_WIN = os.name == "nt"
if _IS_WIN:
    import msvcrt
else:
    import fcntl


class _FileLock:
    """跨平台排他锁；用独立 .lock 文件，不锁数据文件本身。"""

    def __init__(self, path: Path):
        self.path = path
        self.fp = None

    def __enter__(self):
        self.fp = self.path.open("a+b")
        for _ in range(200):  # 最多等 ~10s
            try:
                if _IS_WIN:
                    msvcrt.locking(self.fp.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    fcntl.flock(self.fp.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                return self
            except OSError:
                time.sleep(0.05)
        return self  # 拿不到锁也继续（宁可重复也不能卡死引擎）

    def __exit__(self, *exc):
        try:
            if _IS_WIN:
                self.fp.seek(0)
                msvcrt.locking(self.fp.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(self.fp.fileno(), fcntl.LOCK_UN)
        except Exception:
            pass
        try:
            self.fp.close()
        except Exception:
            pass


def _now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="milliseconds")


class Emitter:
    def __init__(self, log_dir: str | os.PathLike = "./log", account: str | None = None,
                 run: str | None = None, enabled: bool = True):
        self.log_dir = Path(log_dir)
        # 显式指定的账号（构造参数 / 环境变量）：fork 后仍以它为准；
        # 没指定则每次重新推断（见 _adopt_process）
        self._account_hint = account or os.environ.get("OAS_ACCOUNT") or None
        self._account = self._account_hint
        self._account_source = "explicit" if self._account_hint else "unknown"
        self.run_id = run or os.environ.get("OAS_RUN") or f"r-{uuid.uuid4().hex[:4]}"
        self.enabled = enabled
        self.pid = os.getpid()
        self._seq = 0
        self._fp = None
        self._fp_date = None
        self._seqfile = None
        self._lockfile = None
        self._ready = False
        self._aux: dict[str, Emitter] = {}

    @property
    def account(self) -> str:
        # 延迟解析：spawn 子进程在 sitecustomize 阶段还看不到 Process(name=...)
        self._adopt_process()
        if self._account is None:
            n = _mp_name()
            if n:
                self._account = n
                self._account_source = "process"
            else:
                self._account = _guess_account()
                self._account_source = "argv" if self._account != "default" else "unknown"
        return self._account

    @property
    def account_source(self) -> str:
        _ = self.account
        return self._account_source

    def _adopt_process(self):
        """fork 出来的子进程必须重新认领身份。

        OAS 用 multiprocessing.Process(name=config_name) 起每个账号
        （module/server/script_process.py:52），Linux 默认 fork：子进程继承本单例，
        pid 和账号都还是父进程的 —— 于是所有账号的事件写进父进程那个文件，
        并全部标成父进程解析出的账号（argv 里 `--run` 的第一个）。
        表现就是「另一个账号时间轴空白、这个账号混进了别人的任务」。
        """
        pid = os.getpid()
        if pid == self.pid:
            return
        self.pid = pid
        self._account = self._account_hint
        self._account_source = "explicit" if self._account_hint else "unknown"
        # 父进程的句柄不能复用：丢掉后 _setup() 会按新 pid 另开自己的文件
        self._fp = None
        self._fp_date = None
        self._seqfile = None
        self._lockfile = None
        self._ready = False

    # ---------- 路径 ----------
    def _acc_dir(self) -> Path:
        d = self.log_dir / "events" / (self.account or "unknown")
        d.mkdir(parents=True, exist_ok=True)
        return d

    def _setup(self):
        if self._ready:
            return
        d = self._acc_dir()
        self._seqfile = d / "seq"
        self._lockfile = d / ".seq.lock"
        # seq 计数器不存在则从历史文件推断
        if not self._seqfile.exists():
            with _FileLock(self._lockfile):
                if not self._seqfile.exists():
                    self._seqfile.write_text(str(self._scan_max_seq(d)), encoding="utf-8")
        self._rotate(force=True)
        self._ready = True

    @staticmethod
    def _scan_max_seq(d: Path) -> int:
        mx = 0
        for p in d.glob("*.ndjson"):
            try:
                for line in p.open("rb"):
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        mx = max(mx, json.loads(line).get("seq", 0))
                    except Exception:
                        pass
            except OSError:
                pass
        return mx

    def _rotate(self, force: bool = False):
        day = datetime.now().strftime("%Y-%m-%d")
        if not force and day == self._fp_date:
            return
        if self._fp:
            try:
                self._fp.close()
            except Exception:
                pass
        # 每进程独立文件，互不干扰
        path = self._acc_dir() / f"{day}.{self.pid}.ndjson"
        self._fp = path.open("a", encoding="utf-8", buffering=1)
        self._fp_date = day

    def _next_seq(self) -> int:
        """跨进程分配 seq。"""
        with _FileLock(self._lockfile):
            try:
                cur = int(self._seqfile.read_text(encoding="utf-8").strip() or "0")
            except Exception:
                cur = 0
            cur += 1
            try:
                self._seqfile.write_text(str(cur), encoding="utf-8")
            except Exception:
                pass
            return cur

    # ---------- 事件 ----------
    def emit(self, type_: str, data: dict | None = None, *, span: str | None = None,
             parent: str | None = None, run: str | None = None,
             account: str | None = None, account_source: str | None = None,
             origin: str | None = None) -> dict | None:
        if not self.enabled:
            return None
        if origin is None:
            origin = "process" if self.account_source in ("process", "explicit") else "global"
        # 父进程没有账号身份：所有父进程事件进入独立 global 流，绝不猜配置。
        if origin == "global" and self.account != GLOBAL_ACC:
            aux = self._aux.get(GLOBAL_ACC)
            if aux is None:
                aux = Emitter(self.log_dir, account=GLOBAL_ACC, run=self.run_id, enabled=True)
                self._aux[GLOBAL_ACC] = aux
            return aux.emit(type_, data, span=span, parent=parent, run=run,
                            account=GLOBAL_ACC, account_source="global", origin="global")
        # 兼容显式账号覆盖（目前只用于内部调用）；不再是日志前缀推断。
        if account and account != self.account:
            aux = self._aux.get(account)
            if aux is None:
                aux = Emitter(self.log_dir, account=account, run=self.run_id, enabled=True)
                self._aux[account] = aux
            return aux.emit(type_, data, span=span, parent=parent, run=run,
                            account_source=account_source or "explicit", origin=origin)
        try:
            self._adopt_process()
            self._setup()
            seq = self._next_seq()
            evt = {
                "v": V, "seq": seq, "ts": _now_iso(), "acc": self.account,
                "account_source": account_source or self.account_source,
                "origin": origin,
                "run": run if run is not None else self.run_id,
                "type": type_, "span": span, "parent": parent, "data": data or {},
            }
            self._rotate()
            self._fp.write(json.dumps(evt, ensure_ascii=False) + "\n")
            self._fp.flush()
            return evt
        except Exception:
            return None

    def close(self):
        try:
            if self._fp:
                self._fp.close()
        except Exception:
            pass


_MP_DEFAULT_NAMES = ("Process", "SpawnProcess", "ForkProcess", "ForkServerProcess")


def _mp_name() -> str | None:
    """multiprocessing 进程名；默认名（MainProcess / Process-1 …）不是账号，返回 None。"""
    try:
        import multiprocessing as mp
        n = mp.current_process().name
    except Exception:
        return None
    if not n or n == "MainProcess":
        return None
    if n.rsplit("-", 1)[0] in _MP_DEFAULT_NAMES:
        return None
    return n


def _guess_account() -> str:
    """无 OAS_ACCOUNT 时推断账号名。顺序：mp 进程名 → argv(server --run) → script.py 参数 → default。

    进程名必须排在 argv 之前：fork 出来的子进程 argv 还是父进程的
    `server.py --run LEVEL MAVEL`，只有 Process(name=...) 认得出真实账号。
    """
    import sys
    n = _mp_name()
    if n:
        return n
    argv = sys.argv
    for key in ("OAS_ACCOUNT", "OAS_TAP_ACCOUNT"):
        v = os.environ.get(key)
        if v:
            return v
    for i, a in enumerate(argv):
        if a in ("--run", "-r") and i + 1 < len(argv):
            return os.path.splitext(os.path.basename(argv[i + 1]))[0]
    for i, a in enumerate(argv):
        if a.endswith("script.py") and i + 1 < len(argv):
            return os.path.splitext(os.path.basename(argv[i + 1]))[0]
    return "default"


_singleton: Emitter | None = None


def get_emitter() -> Emitter:
    global _singleton
    if _singleton is None:
        _singleton = Emitter(enabled=os.environ.get("OAS_TAP", "1") != "0")
    return _singleton
