#!/usr/bin/env bash
# 一眼看现状：gateway、账号、OAS 容器、代码版本。默认人话，--json 机器可读。
#
#   ./scripts/status.sh
#   ./scripts/status.sh --json
set -uo pipefail

if ! command -v python3 >/dev/null 2>&1; then
  echo "status: 需要 python3" >&2
  exit 2
fi

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
export AGENT_KIT_ROOT="$ROOT"
exec python3 - "$@" <<'PY'
import json
import os
import subprocess
import urllib.request
from datetime import datetime
from pathlib import Path

AS_JSON = "--json" in __import__("sys").argv[1:]
repo = Path(os.environ.get("AGENT_KIT_ROOT") or os.getcwd())
GATEWAY = (os.environ.get("GATEWAY_URL") or "http://127.0.0.1:8765").rstrip("/")
CONTAINER = os.environ.get("OAS_CONTAINER") or "oas"
OAS_ROOT = Path(os.environ.get("OAS_ROOT") or "/mnt/disk1/appdata/yys-unraid-redroid/OnmyojiAutoScript")
TOKEN_FILE = repo / "gateway" / "oas-service.json"


def run(args, timeout=8):
    try:
        p = subprocess.run(args, capture_output=True, text=True, timeout=timeout)
        return p.returncode, p.stdout.strip(), p.stderr.strip()
    except Exception as e:  # noqa: BLE001
        return -1, "", str(e)


def get(path):
    try:
        with urllib.request.urlopen(GATEWAY + path, timeout=4) as r:
            return json.loads(r.read().decode("utf-8", "replace"))
    except Exception as e:  # noqa: BLE001
        return {"_error": str(e)}


health = get("/api/health")
accounts = get("/api/accounts")
if isinstance(accounts, dict):
    accounts = []

rc, cstatus, cerr = run(["docker", "inspect", CONTAINER, "--format",
                         "{{.State.Status}}|{{.Config.Image}}|{{.State.StartedAt}}"])
container = {"status": "missing", "error": cerr[-160:]}
if rc == 0:
    st, _, rest = cstatus.partition("|")
    image, _, started = rest.partition("|")
    container = {"status": st, "image": image, "started_at": started}

git = {}
if (OAS_ROOT / ".git").exists():
    git["branch"] = run(["git", "-C", str(OAS_ROOT), "rev-parse", "--abbrev-ref", "HEAD"])[1]
    git["head"] = run(["git", "-C", str(OAS_ROOT), "rev-parse", "--short", "HEAD"])[1]
    git["dirty"] = bool(run(["git", "-C", str(OAS_ROOT), "status", "--porcelain", "-uno"])[1])

token_set = False
if TOKEN_FILE.exists():
    try:
        token_set = bool(json.loads(TOKEN_FILE.read_text(encoding="utf-8")).get("token"))
    except Exception:  # noqa: BLE001
        pass

out = {
    "checked_at": datetime.now().astimezone().isoformat(timespec="seconds"),
    "gateway": {"url": GATEWAY, "status": health.get("status", "unreachable"),
                "proc_mode": (health.get("gateway") or {}).get("proc_mode")},
    "accounts": [{"id": a.get("id"), "state": a.get("state"),
                  "task": ((a.get("current") or {}).get("task_label") or
                           (a.get("current") or {}).get("task")),
                  "next": ((a.get("next") or {}).get("label") or (a.get("next") or {}).get("task"))}
                 for a in accounts],
    "oas": {**container, **git, "root": str(OAS_ROOT)},
    "service_token_set": token_set,
}

if AS_JSON:
    print(json.dumps(out, ensure_ascii=False, indent=2))
else:
    print(f"OAS Cockpit status · {out['checked_at']}")
    print(f"  gateway: {out['gateway']['status']}  ({GATEWAY}, proc_mode={out['gateway']['proc_mode']})")
    print(f"  OAS:     {container.get('status')}  {container.get('image','')}  {git.get('branch','')}@{git.get('head','')}"
          + ("  [dirty]" if git.get("dirty") else ""))
    print(f"  token:   {'已生成' if token_set else '未生成'}  ({TOKEN_FILE})")
    for a in out["accounts"]:
        print(f"  - {a['id']:<8} {a['state']:<12} 当前={a['task'] or '—'}  下次={a['next'] or '—'}")
PY
