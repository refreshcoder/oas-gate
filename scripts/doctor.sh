#!/usr/bin/env bash
# 环境自检：给人和 agent 共用。默认输出人话；--json 输出机器可读。
#
# 用法：
#   ./scripts/doctor.sh
#   ./scripts/doctor.sh --json
#   OAS_ROOT=/path GATEWAY_URL=http://127.0.0.1:8765 ./scripts/doctor.sh --json
#
# 退出码：0 = ok/warn；1 = 有 error（需要修）；2 = 脚本自身无法运行（缺 python3）
set -uo pipefail

if ! command -v python3 >/dev/null 2>&1; then
  echo "doctor: 需要 python3 才能运行（没有就无法做结构化自检）" >&2
  exit 2
fi

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
export AGENT_KIT_ROOT="$ROOT"
exec python3 - "$@" <<'PY'
import json
import os
import shutil
import socket
import subprocess
import sys
import urllib.request
from datetime import datetime
from pathlib import Path

AS_JSON = "--json" in sys.argv[1:]

ROOT = Path(__file__).resolve() if "__file__" in globals() else Path.cwd()
# 通过 bash 传入更可靠：从脚本位置推仓库根
script = Path(os.environ.get("DOCTOR_SCRIPT", ""))
# 这里 __file__ 是 "-"（stdin），改用环境变量
repo = Path(os.environ.get("AGENT_KIT_ROOT") or os.environ.get("PWD") or ".")
OAS_ROOT = Path(os.environ.get("OAS_ROOT") or "/mnt/disk1/appdata/yys-unraid-redroid/OnmyojiAutoScript")
GATEWAY_URL = (os.environ.get("GATEWAY_URL") or "http://127.0.0.1:8765").rstrip("/")
OAS_SERVER = (os.environ.get("OAS_SERVER_URL") or "http://172.31.99.2:22267").rstrip("/")
CONTAINER = os.environ.get("OAS_CONTAINER") or "oas"
TOKEN_FILE = repo / "gateway" / "oas-service.json"

checks = {}
errors = []
warns = []


def add(name, ok, **kwargs):
    item = {"ok": ok, **kwargs}
    checks[name] = item
    if ok is False:
        errors.append({"code": name.upper(), "message": kwargs.get("error") or kwargs.get("hint") or name})
    return item


def run(args, timeout=10):
    try:
        p = subprocess.run(args, capture_output=True, text=True, timeout=timeout)
        return p.returncode, p.stdout.strip(), p.stderr.strip()
    except Exception as e:  # noqa: BLE001
        return -1, "", f"{type(e).__name__}: {e}"


# --- 主机 ---
add("host", True, hostname=socket.gethostname(), user=os.environ.get("USER") or os.environ.get("LOGNAME") or "?",
    python=sys.version.split()[0], platform=" ".join(os.uname())[:120])

# --- docker ---
docker_bin = shutil.which("docker")
if not docker_bin:
    add("docker", False, error="找不到 docker 命令")
else:
    rc, out, err = run(["docker", "info", "--format", "{{.ServerVersion}}"], timeout=8)
    add("docker", rc == 0, version=out, error="" if rc == 0 else (err or "docker daemon 不可达"))
    if rc == 0:
        rc2, out2, err2 = run(["docker", "inspect", CONTAINER, "--format",
                               "{{.State.Status}}|{{.Config.Image}}"], timeout=8)
        if rc2 == 0:
            status, _, image = out2.partition("|")
            add("oas_container", status == "running", status=status, image=image,
                error="" if status == "running" else f"容器状态 {status}")
        else:
            add("oas_container", False, error=err2[-200:] or "容器不存在")

# --- gateway ---
try:
    with urllib.request.urlopen(GATEWAY_URL + "/api/health", timeout=4) as r:
        health = json.loads(r.read().decode("utf-8", "replace"))
    add("gateway", health.get("status") != "error", url=GATEWAY_URL, status=health.get("status"),
        proc_mode=(health.get("gateway") or {}).get("proc_mode"), health=health)
except Exception as e:  # noqa: BLE001
    add("gateway", False, url=GATEWAY_URL, error=f"连不上 gateway：{e}")

# 端口
try:
    s = socket.create_connection(("127.0.0.1", 8765), timeout=2)
    s.close()
    add("port_8765", True)
except Exception as e:  # noqa: BLE001
    add("port_8765", False, error=str(e))

# --- OAS HTTP ---
try:
    with urllib.request.urlopen(OAS_SERVER + "/script_menu", timeout=4) as r:
        r.read(2048)
    add("oas_server", True, url=OAS_SERVER)
except Exception as e:  # noqa: BLE001
    add("oas_server", False, url=OAS_SERVER, error=f"连不上 OAS：{e}")

# --- OAS 仓库 ---
if OAS_ROOT.is_dir():
    add("oas_root", True, path=str(OAS_ROOT))
    rc, out, err = run(["git", "-C", str(OAS_ROOT), "rev-parse", "--abbrev-ref", "HEAD"])
    rc2, head, _ = run(["git", "-C", str(OAS_ROOT), "rev-parse", "--short", "HEAD"])
    rc3, dirty, _ = run(["git", "-C", str(OAS_ROOT), "status", "--porcelain", "-uno"])
    add("oas_git", rc == 0, branch=out, head=head, dirty=bool(dirty),
        error="" if rc == 0 else (err or "不是 git 仓库"))
else:
    add("oas_root", False, path=str(OAS_ROOT), error="OAS 目录不存在")

# --- 事件目录 / DB / token ---
event_root = Path(os.environ.get("OAS_EVENT_ROOT") or (OAS_ROOT / "log" / "events"))
add("event_root", event_root.is_dir(), path=str(event_root),
    error="" if event_root.is_dir() else "事件目录不存在（tap 没产出）")

db = repo / "gateway" / "engine" / "cockpit.db"
add("db", db.exists() and os.access(db, os.R_OK), path=str(db),
    error="" if db.exists() else "cockpit.db 不存在（gateway 没启动过？）")

token_ok = False
token_hint = ""
if TOKEN_FILE.exists():
    try:
        token_ok = bool(json.loads(TOKEN_FILE.read_text(encoding="utf-8")).get("token"))
        token_hint = "token 已生成"
    except Exception as e:  # noqa: BLE001
        token_hint = f"token 文件损坏：{e}"
else:
    token_hint = "token 文件不存在（gateway 首次启动会生成）"
add("service_token", token_ok, path=str(TOKEN_FILE), hint=token_hint,
    error="" if token_ok else token_hint)

# --- 磁盘 ---
try:
    du = shutil.disk_usage(str(OAS_ROOT if OAS_ROOT.is_dir() else repo))
    ok = du.free > 2 * 1024**3
    add("disk", ok, free_gb=round(du.free / 1024**3, 1),
        error="" if ok else "磁盘剩余 < 2GB")
except Exception as e:  # noqa: BLE001
    add("disk", None, error=str(e))

# --- adb（可选） ---
adb = shutil.which("adb")
if adb:
    rc, out, _ = run(["adb", "devices"], timeout=5)
    lines = [l for l in out.splitlines() if "\tdevice" in l]
    add("adb", True, devices=len(lines), detail=lines[:6])
else:
    add("adb", None, hint="宿主机没有 adb（容器内仍有 adb，不影响 OAS）")

status = "error" if errors else ("degraded" if any(v.get("ok") is False for v in checks.values()) else "ok")
result = {
    "status": status,
    "checked_at": datetime.now().astimezone().isoformat(timespec="seconds"),
    "root": str(repo),
    "oas_root": str(OAS_ROOT),
    "checks": checks,
    "errors": errors,
}

if AS_JSON:
    print(json.dumps(result, ensure_ascii=False, indent=2))
else:
    print(f"OAS Cockpit doctor · {result['checked_at']}")
    print(f"  仓库: {repo}   OAS: {OAS_ROOT}")
    for name, c in checks.items():
        ok = c.get("ok")
        mark = "✓" if ok is True else ("!" if ok is None else "✗")
        detail = c.get("error") or c.get("hint") or c.get("status") or c.get("version") or ""
        print(f"  {mark} {name:16} {str(detail)[:110]}")
    print(f"\nstatus: {status}   errors: {len(errors)}")
    if errors:
        print("下一步：")
        for e in errors:
            print(f"  - {e['code']}: {e['message']}")

sys.exit(1 if errors else 0)
PY
