#!/usr/bin/env bash
# 安装/更新后的冒烟验收：只读，不改任何状态。给人和 agent 共用。
#
#   ./scripts/smoke.sh
#   ./scripts/smoke.sh --json
#
# 退出码：0 全过；1 有失败
set -uo pipefail

if ! command -v python3 >/dev/null 2>&1; then
  echo "smoke: 需要 python3" >&2
  exit 2
fi

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
export AGENT_KIT_ROOT="$ROOT"
exec python3 - "$@" <<'PY'
import json
import os
import sys
import urllib.request
from pathlib import Path

AS_JSON = "--json" in sys.argv[1:]
repo = Path(os.environ.get("AGENT_KIT_ROOT") or os.getcwd())
BASE = (os.environ.get("GATEWAY_URL") or "http://127.0.0.1:8765").rstrip("/")
TOKEN_FILE = repo / "gateway" / "oas-service.json"

results = []


def check(name, fn):
    try:
        detail = fn()
        results.append({"name": name, "ok": True, "detail": detail})
    except Exception as e:  # noqa: BLE001
        results.append({"name": name, "ok": False, "error": f"{type(e).__name__}: {e}"})


def get(path, headers=None):
    req = urllib.request.Request(BASE + path, headers=headers or {})
    with urllib.request.urlopen(req, timeout=6) as r:
        body = r.read().decode("utf-8", "replace")
        return r.status, body


def openapi():
    s, b = get("/openapi.json")
    n = len(json.loads(b).get("paths") or {})
    assert n >= 10, f"paths 太少：{n}"
    return f"{n} paths"
check("openapi", openapi)

def accounts():
    s, b = get("/api/accounts")
    data = json.loads(b)
    assert isinstance(data, list), "accounts 不是数组"
    return f"{len(data)} 个账号"
check("accounts", accounts)

def ai():
    s, b = get("/api/ai")
    d = json.loads(b)
    assert "mode" in d, "缺少 mode"
    return f"mode={d.get('mode')} enabled={d.get('enabled')}"
check("ai", ai)

def health():
    s, b = get("/api/health")
    d = json.loads(b)
    assert d.get("status") in ("ok", "degraded"), f"status={d.get('status')}"
    return f"status={d.get('status')}"
check("health", health)

def daily():
    s, b = get("/api/report/daily?days=1")
    json.loads(b)
    return "ok"
check("daily_report", daily)

def oas_service():
    if not TOKEN_FILE.exists():
        return "skipped（无 token 文件）"
    token = json.loads(TOKEN_FILE.read_text(encoding="utf-8")).get("token") or ""
    if not token:
        return "skipped（token 为空）"
    s, b = get("/api/oas/status", {"X-OAS-Token": token})
    d = json.loads(b)
    assert d.get("repo", {}).get("ok") is not False, d
    return f"branch={d.get('repo', {}).get('branch')} container={d.get('container', {}).get('status')}"
check("oas_service", oas_service)

failed = [r for r in results if not r["ok"]]
if AS_JSON:
    print(json.dumps({"ok": not failed, "results": results}, ensure_ascii=False, indent=2))
else:
    for r in results:
        print(("✓ " if r["ok"] else "✗ ") + r["name"] + "  " + str(r.get("detail") or r.get("error") or ""))
    print(f"\n{len(results) - len(failed)}/{len(results)} passed")

sys.exit(1 if failed else 0)
PY
