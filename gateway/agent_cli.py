"""跨平台 agent CLI：doctor / status / smoke / gateway start|stop|restart。

为什么不用 bash：Windows 原生（场景 3）没有 bash；把运维逻辑放进 Python 后，
Linux / Windows 共用同一套检查，`.sh` / `.ps1` 只做薄包装。

用法：
  python gateway/agent_cli.py doctor --json
  python gateway/agent_cli.py status --json
  python gateway/agent_cli.py smoke --json
  python gateway/agent_cli.py gateway start|stop|restart|status
"""
from __future__ import annotations

import argparse
import json
import os
import platform
import shutil
import socket
import subprocess
import sys
import time
import urllib.request
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
GATEWAY_DIR = ROOT / "gateway"
DB = GATEWAY_DIR / "engine" / "cockpit.db"
TOKEN_FILE = GATEWAY_DIR / "oas-service.json"
PID_FILE = GATEWAY_DIR / ".gateway.pid"
LOG_DIR = ROOT / "log"
GATEWAY_PORT = int(os.environ.get("GATEWAY_PORT") or 8765)
GATEWAY_URL = (os.environ.get("GATEWAY_URL") or f"http://127.0.0.1:{GATEWAY_PORT}").rstrip("/")

DEFAULT_OAS_ROOT = "/mnt/disk1/appdata/yys-unraid-redroid/OnmyojiAutoScript"
OAS_URL_CANDIDATES = [
    os.environ.get("OAS_SERVER_URL") or "",
    "http://127.0.0.1:22267",
    "http://172.31.99.2:22267",
]


def env(key: str, default: str = "") -> str:
    return os.environ.get(key) or default


def oas_root() -> Path:
    p = env("OAS_ROOT")
    if p:
        return Path(p)
    if Path(DEFAULT_OAS_ROOT).is_dir():
        return Path(DEFAULT_OAS_ROOT)
    return Path(DEFAULT_OAS_ROOT)


def event_root() -> Path:
    p = env("OAS_EVENT_ROOT")
    return Path(p) if p else oas_root() / "log" / "events"


def run(args: list[str], timeout: float = 10.0) -> tuple[int, str, str]:
    try:
        p = subprocess.run(args, capture_output=True, text=True, timeout=timeout)
        return p.returncode, (p.stdout or "").strip(), (p.stderr or "").strip()
    except Exception as e:  # noqa: BLE001
        return -1, "", f"{type(e).__name__}: {e}"


def http_json(url: str, timeout: float = 5.0):
    with urllib.request.urlopen(url, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8", "replace"))


def http_ok(url: str, timeout: float = 4.0) -> bool:
    try:
        with urllib.request.urlopen(url, timeout=timeout) as r:
            r.read(1024)
        return True
    except Exception:  # noqa: BLE001
        return False


def gateway_health():
    try:
        return http_json(GATEWAY_URL + "/api/health", timeout=4)
    except Exception:  # noqa: BLE001
        return None


def docker_info():
    if not shutil.which("docker"):
        return None, "未安装 docker（原生 OAS 模式不需要）"
    rc, out, err = run(["docker", "info", "--format", "{{.ServerVersion}}"], timeout=8)
    if rc != 0:
        return None, err[-200:] or "docker daemon 不可达"
    return out, ""


def container_info():
    name = env("OAS_CONTAINER", "oas")
    rc, out, err = run(["docker", "inspect", name, "--format",
                        "{{.State.Status}}|{{.Config.Image}}|{{.State.StartedAt}}"], timeout=6)
    if rc != 0:
        return {"ok": None, "error": err[-200:] or "容器不存在"}
    st, _, rest = out.partition("|")
    image, _, started = rest.partition("|")
    return {"ok": st == "running", "status": st, "image": image, "started_at": started}


def oas_server_info():
    """返回 (url, ok)。优先环境变量，其次本机（原生 OAS），最后当前 Docker 桥。"""
    for url in OAS_URL_CANDIDATES:
        if not url:
            continue
        if http_ok(url.rstrip("/") + "/script_menu"):
            return url.rstrip("/"), True
    for url in OAS_URL_CANDIDATES:
        if url:
            return url.rstrip("/"), False
    return "http://127.0.0.1:22267", False


def git_state() -> dict:
    root = oas_root()
    if not (root / ".git").exists():
        return {"ok": False, "root": str(root), "error": "不是 git 仓库"}
    rc, branch, _ = run(["git", "-C", str(root), "rev-parse", "--abbrev-ref", "HEAD"])
    _, head, _ = run(["git", "-C", str(root), "rev-parse", "--short", "HEAD"])
    _, dirty, _ = run(["git", "-C", str(root), "status", "--porcelain", "-uno"])
    return {"ok": rc == 0, "root": str(root), "branch": branch, "head": head, "dirty": bool(dirty)}


def token_set() -> bool:
    try:
        return bool(json.loads(TOKEN_FILE.read_text(encoding="utf-8")).get("token"))
    except Exception:  # noqa: BLE001
        return False


_STRAY_CODE = r"""
import glob,json,os,re,time
now=time.time(); out=[]
for fd in glob.glob('/proc/[0-9]*/fd/*'):
    try: link=os.readlink(fd)
    except Exception: continue
    m=re.search(r'/(\d{4}-\d{2}-\d{2})_([^/]+)\.txt$', link)
    if not m: continue
    pid=fd.split('/')[2]
    if pid == '1': continue
    try: age=int(now-os.stat(link).st_mtime)
    except Exception: continue
    out.append({'pid': int(pid), 'account': m.group(2), 'age_s': age, 'log': os.path.basename(link)})
print(json.dumps(out))
"""


def stray_processes(container: str | None) -> list[dict] | None:
    """找出「仍持有账号日志、但很久没写入」的 OAS 进程。

    OAS 正常等待任务时也会每分钟写 RES_SNAPSHOT；超过 15 分钟无写入
    基本就是日志管道/进程卡死（12-10 LEVEL 就是这种状态）。
    """
    script = _STRAY_CODE
    if container and shutil.which("docker"):
        rc, out, _ = run(["docker", "exec", container, "python", "-c", script], timeout=12)
        if rc != 0:
            return None
        try:
            items = json.loads(out)
        except Exception:  # noqa: BLE001
            return None
    elif platform.system() != "Windows":
        try:
            import subprocess as _sp
            proc = _sp.run([sys.executable, "-c", script], capture_output=True, text=True, timeout=12)
            if proc.returncode != 0:
                return None
            items = json.loads(proc.stdout or "[]")
        except Exception:  # noqa: BLE001
            return None
    else:
        return None
    return [x for x in items if int(x.get("age_s", 0)) > 900]


def _host_info() -> dict:
    return {
        "hostname": socket.gethostname(),
        "platform": platform.platform(),
        "system": platform.system(),
        "release": platform.release(),
        "python": platform.python_version(),
        "user": os.environ.get("USER") or os.environ.get("USERNAME") or "?",
    }


def _print(obj, as_json: bool, human):
    if as_json:
        print(json.dumps(obj, ensure_ascii=False, indent=2))
    else:
        human(obj)


# ───────────────────────── doctor ─────────────────────────

def cmd_doctor(args) -> int:
    checks: dict[str, dict] = {}
    errors: list[dict] = []
    warns: list[dict] = []

    def add(name, ok, severity="warn", **kw):
        checks[name] = {"ok": ok, **kw}
        if ok is False:
            item = {"code": name.upper(), "message": kw.get("error") or kw.get("hint") or name}
            (errors if severity == "error" else warns).append(item)

    add("host", True, severity="warn", **_host_info())

    docker_ver, docker_err = docker_info()
    if not shutil.which("docker"):
        add("docker", None, severity="warn", hint=docker_err)
    else:
        add("docker", docker_ver is not None, severity="warn",
            version=docker_ver or "", hint="" if docker_ver else docker_err)

    cont = container_info() if docker_ver else {"ok": None, "hint": "未安装 docker"}
    add("oas_container", cont.get("ok"), severity="warn", **{k: v for k, v in cont.items() if k != "ok"})

    server_url, server_ok = oas_server_info()
    add("oas_server", server_ok, severity="error", url=server_url,
        error="" if server_ok else "连不上 OAS HTTP")
    oas_mode = "docker" if cont.get("ok") else ("native" if server_ok else "offline")

    health = gateway_health()
    add("gateway", health is not None, severity="error", url=GATEWAY_URL,
        status=(health or {}).get("status"),
        error="" if health else "连不上 gateway")

    try:
        s = socket.create_connection(("127.0.0.1", GATEWAY_PORT), timeout=2)
        s.close()
        add("port_%d" % GATEWAY_PORT, True, severity="warn")
    except Exception as e:  # noqa: BLE001
        add("port_%d" % GATEWAY_PORT, False, severity="warn", error=str(e))

    root = oas_root()
    add("oas_root", root.is_dir(), severity="error", path=str(root),
        error="" if root.is_dir() else "OAS 目录不存在")
    git = git_state()
    add("oas_git", git.get("ok"), severity="warn", **{k: v for k, v in git.items() if k != "ok"})

    ev = event_root()
    add("event_root", ev.is_dir(), severity="error", path=str(ev),
        error="" if ev.is_dir() else "事件目录不存在（tap 没产出）")

    add("db", DB.exists() and os.access(DB, os.R_OK), severity="error", path=str(DB),
        error="" if DB.exists() else "cockpit.db 不存在（gateway 没启动过？）")

    add("service_token", token_set(), severity="warn", path=str(TOKEN_FILE),
        hint="token 未生成（gateway 首次启动会生成）" if not token_set() else "")

    try:
        du = shutil.disk_usage(str(root if root.is_dir() else ROOT))
        add("disk", du.free > 2 * 1024**3, severity="warn", free_gb=round(du.free / 1024**3, 1))
    except Exception as e:  # noqa: BLE001
        add("disk", None, severity="warn", error=str(e))

    stray = stray_processes(env("OAS_CONTAINER", "oas") if oas_mode == "docker" else None)
    if stray:
        # gateway 投影说账号在 RUNNING 时，长时间无日志可能是长战斗/长任务，
        # 不能只凭日志 mtime 判僵死；只报「投影已空闲却仍持有日志」的进程。
        try:
            accs = _accounts() or []
            states = {a.get("id"): a.get("state") for a in accs if isinstance(a, dict)}
            stray = [x for x in stray if states.get(x.get("account")) not in ("RUNNING", "PREPARING")]
        except Exception:  # noqa: BLE001
            pass
    if stray is None:
        add("oas_stray", None, severity="warn", hint="原生 Windows 或无法读取容器进程，跳过")
    elif stray:
        add("oas_stray", False, severity="warn",
            accounts=[f"{x['account']}(pid={x['pid']}, {x['age_s']//60}min 无日志)" for x in stray],
            error="发现僵死 OAS 进程：仍持有账号日志但长时间无写入")
    else:
        add("oas_stray", True, severity="warn")

    adb = shutil.which("adb")
    if adb:
        rc, out, _ = run(["adb", "devices"], timeout=5)
        devices = [l for l in out.splitlines() if "\tdevice" in l]
        add("adb", True, severity="warn", devices=len(devices), detail=devices[:6])
    else:
        add("adb", None, severity="warn", hint="宿主机没有 adb（原生 OAS 模式下需要）")

    status = "error" if errors else ("degraded" if warns else "ok")
    obj = {
        "status": status,
        "checked_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "mode": oas_mode,
        "root": str(ROOT),
        "oas_root": str(root),
        "checks": checks,
        "errors": errors,
        "warnings": warns,
    }

    def human(o):
        print(f"OAS Cockpit doctor · {o['checked_at']}  mode={o['mode']}")
        print(f"  repo: {o['root']}   OAS: {o['oas_root']}")
        for name, c in o["checks"].items():
            ok = c.get("ok")
            mark = "✓" if ok is True else ("!" if ok is None else "✗")
            detail = c.get("error") or c.get("hint") or c.get("status") or c.get("version") or ""
            print(f"  {mark} {name:16} {str(detail)[:110]}")
        print(f"\nstatus: {o['status']}   errors: {len(o['errors'])}   warnings: {len(o['warnings'])}")
        for e in o["errors"]:
            print(f"  ERROR {e['code']}: {e['message']}")

    _print(obj, args.json, human)
    return 1 if errors else 0


# ───────────────────────── status ─────────────────────────

def _accounts():
    try:
        data = http_json(GATEWAY_URL + "/api/accounts", timeout=4)
        return data if isinstance(data, list) else []
    except Exception:  # noqa: BLE001
        return []


def cmd_status(args) -> int:
    health = gateway_health() or {}
    cont = container_info()
    git = git_state()
    server_url, server_ok = oas_server_info()
    mode = "docker" if cont.get("ok") else ("native" if server_ok else "offline")
    obj = {
        "checked_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "mode": mode,
        "gateway": {"url": GATEWAY_URL, "status": health.get("status", "unreachable"),
                    "proc_mode": (health.get("gateway") or {}).get("proc_mode")},
        "accounts": [{"id": a.get("id"), "state": a.get("state"),
                      "task": ((a.get("current") or {}).get("task_label") or (a.get("current") or {}).get("task")),
                      "next": ((a.get("next") or {}).get("label") or (a.get("next") or {}).get("task"))}
                     for a in _accounts()],
        "oas": {**cont, **git, "url": server_url, "root": str(oas_root())},
        "service_token_set": token_set(),
    }

    def human(o):
        print(f"OAS Cockpit status · {o['checked_at']}  mode={o['mode']}")
        print(f"  gateway: {o['gateway']['status']}  ({GATEWAY_URL}, proc_mode={o['gateway']['proc_mode']})")
        oas = o["oas"]
        print(f"  OAS:     {oas.get('status') or ('native' if server_ok else 'offline')}  "
              f"{oas.get('image','')}  {oas.get('branch','')}@{oas.get('head','')}  {server_url}"
              + ("  [dirty]" if oas.get("dirty") else ""))
        print(f"  token:   {'已生成' if o['service_token_set'] else '未生成'}")
        for a in o["accounts"]:
            print(f"  - {a['id']:<8} {a['state']:<12} 当前={a['task'] or '—'}  下次={a['next'] or '—'}")

    _print(obj, args.json, human)
    return 0


# ───────────────────────── smoke ─────────────────────────

def cmd_smoke(args) -> int:
    results = []

    def check(name, fn):
        try:
            results.append({"name": name, "ok": True, "detail": fn()})
        except Exception as e:  # noqa: BLE001
            results.append({"name": name, "ok": False, "error": f"{type(e).__name__}: {e}"})

    def get(path, headers=None):
        req = urllib.request.Request(GATEWAY_URL + path, headers=headers or {})
        with urllib.request.urlopen(req, timeout=6) as r:
            return json.loads(r.read().decode("utf-8", "replace"))

    def openapi():
        n = len(get("/openapi.json").get("paths") or {})
        assert n >= 10, f"paths 太少：{n}"
        return f"{n} paths"

    def accounts():
        d = get("/api/accounts")
        assert isinstance(d, list), "accounts 不是数组"
        return f"{len(d)} 个账号"

    def ai():
        d = get("/api/ai")
        assert "mode" in d, "缺少 mode"
        return f"mode={d.get('mode')} enabled={d.get('enabled')}"

    def health():
        d = get("/api/health")
        assert d.get("status") in ("ok", "degraded"), f"status={d.get('status')}"
        return f"status={d.get('status')}"

    def daily():
        get("/api/report/daily?format=json")
        return "ok"

    def oas_service():
        if not TOKEN_FILE.exists() or not token_set():
            return "skipped（无 token）"
        token = json.loads(TOKEN_FILE.read_text(encoding="utf-8"))["token"]
        d = get("/api/oas/status", {"X-OAS-Token": token})
        assert d.get("repo", {}).get("ok") is not False, d
        return f"branch={d.get('repo', {}).get('branch')} container={d.get('container', {}).get('status')}"

    for name, fn in [("openapi", openapi), ("accounts", accounts), ("ai", ai),
                     ("health", health), ("daily_report", daily), ("oas_service", oas_service)]:
        check(name, fn)

    failed = [r for r in results if not r["ok"]]
    obj = {"ok": not failed, "results": results}

    def human(o):
        for r in o["results"]:
            print(("✓ " if r["ok"] else "✗ ") + r["name"] + "  " + str(r.get("detail") or r.get("error") or ""))
        print(f"\n{len(results) - len(failed)}/{len(results)} passed")

    _print(obj, args.json, human)
    return 1 if failed else 0


# ───────────────────────── gateway 进程 ─────────────────────────

def _pid() -> int | None:
    try:
        pid = int(PID_FILE.read_text().strip())
        os.kill(pid, 0)
        return pid
    except Exception:  # noqa: BLE001
        return None


def _port_owner() -> int | None:
    """找 8765 的监听进程（无 PID 文件时的兜底）。"""
    try:
        if os.name == "nt":
            p = subprocess.run(["netstat", "-ano"], capture_output=True, text=True, timeout=8)
            for line in (p.stdout or "").splitlines():
                if f":{GATEWAY_PORT}" in line and "LISTENING" in line.upper():
                    parts = line.split()
                    if parts and parts[-1].isdigit():
                        return int(parts[-1])
        else:
            p = subprocess.run(["ss", "-ltnp"], capture_output=True, text=True, timeout=5)
            for line in (p.stdout or "").splitlines():
                if f":{GATEWAY_PORT}" in line and "pid=" in line:
                    pid = line.split("pid=")[1].split(",")[0]
                    if pid.isdigit():
                        return int(pid)
    except Exception:  # noqa: BLE001
        pass
    return None


def _port_open() -> bool:
    try:
        s = socket.create_connection(("127.0.0.1", GATEWAY_PORT), timeout=1)
        s.close()
        return True
    except Exception:  # noqa: BLE001
        return False


def _wait_health(timeout: float) -> bool:
    end = time.time() + timeout
    while time.time() < end:
        if http_ok(GATEWAY_URL + "/api/health", timeout=2):
            return True
        time.sleep(1)
    return False


def _gateway_env() -> dict:
    e = dict(os.environ)
    if not e.get("OAS_ROOT"):
        default = Path(DEFAULT_OAS_ROOT)
        if default.is_dir():
            e["OAS_ROOT"] = str(default)
    if e.get("OAS_ROOT") and not e.get("OAS_EVENT_ROOT"):
        e["OAS_EVENT_ROOT"] = str(Path(e["OAS_ROOT"]) / "log" / "events")
    if not e.get("OAS_SERVER_URL"):
        url, ok = oas_server_info()
        e["OAS_SERVER_URL"] = url if ok else "http://127.0.0.1:22267"
    e.setdefault("OAS_CONTAINER", "oas")
    e.setdefault("TZ", "Asia/Shanghai")
    return e


def cmd_gateway(args) -> int:
    action = args.action
    pid = _pid()

    if action == "status":
        health = gateway_health()
        print(json.dumps({"pid": pid, "running": pid is not None,
                          "health": (health or {}).get("status", "unreachable")},
                         ensure_ascii=False, indent=2) if args.json else
              f"gateway pid={pid or '—'} health={(health or {}).get('status', 'unreachable')}")
        return 0 if pid else 1

    if action == "stop":
        if not pid:
            pid = _port_owner()
            if pid:
                print(f"PID 文件缺失，按端口找到 gateway pid={pid}")
        if not pid:
            print("gateway 未在运行（没有 PID 文件，端口也没有监听）")
            return 0
        try:
            os.kill(pid, 15)  # SIGTERM；Windows 上 Python 也接受 15 -> terminate 语义
        except Exception:  # noqa: BLE001
            pass
        for _ in range(20):
            try:
                os.kill(pid, 0)
                time.sleep(0.5)
            except Exception:  # noqa: BLE001
                break
        else:
            try:
                os.kill(pid, 9)
            except Exception:  # noqa: BLE001
                pass
        try:
            PID_FILE.unlink()
        except OSError:
            pass
        print("gateway 已停止")
        return 0

    if action in ("start", "restart"):
        if not pid and _port_open():
            owner = _port_owner()
            print(f"端口 {GATEWAY_PORT} 已被占用（pid={owner}），但没有 PID 文件。"
                  f"先执行 stop（会按端口查）或手工处理。", file=sys.stderr)
            return 2
        if pid:
            if action == "start":
                print(f"gateway 已在运行（pid={pid}）")
                return 0
            cmd_gateway(argparse.Namespace(action="stop", json=args.json))

        try:
            import uvicorn  # noqa: F401
        except Exception:
            print("当前 Python 缺少 uvicorn：请用 gateway/.venv 的 Python 运行本命令，"
                  "或先 pip install -r gateway/requirements.txt", file=sys.stderr)
            return 2

        LOG_DIR.mkdir(parents=True, exist_ok=True)
        log = LOG_DIR / "gateway.log"
        out = open(log, "ab")
        kwargs = dict(cwd=str(GATEWAY_DIR), env=_gateway_env(), stdout=out, stderr=subprocess.STDOUT,
                      stdin=subprocess.DEVNULL, close_fds=True)
        if os.name == "nt":
            kwargs["creationflags"] = 0x00000008 | 0x00000200  # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
        else:
            kwargs["start_new_session"] = True
        proc = subprocess.Popen([sys.executable, "-m", "uvicorn", "main:app",
                                 "--host", "0.0.0.0", "--port", str(GATEWAY_PORT)], **kwargs)
        PID_FILE.write_text(str(proc.pid))
        ok = _wait_health(90)
        print(f"gateway 启动{'成功' if ok else '超时'} pid={proc.pid} log={log}")
        return 0 if ok else 1

    print(f"未知 action：{action}", file=sys.stderr)
    return 2


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="agent_cli", description="OAS Cockpit agent 工具")
    sub = parser.add_subparsers(dest="cmd", required=True)
    for name, fn in [("doctor", cmd_doctor), ("status", cmd_status), ("smoke", cmd_smoke)]:
        p = sub.add_parser(name)
        p.add_argument("--json", action="store_true")
        p.set_defaults(func=fn)
    p = sub.add_parser("gateway")
    p.add_argument("action", choices=["start", "stop", "restart", "status"])
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_gateway)
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
