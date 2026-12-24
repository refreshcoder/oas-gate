"""Offline configuration validation for Runner assets/accounts."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import settings
from .device import discover_accounts


def validate(asset_root: str | Path, oas_root: str | Path) -> dict:
    asset_root = Path(asset_root)
    oas_root = Path(oas_root)
    errors: list[str] = []
    warnings: list[str] = []

    def read(name: str):
        p = asset_root / name
        if not p.is_file():
            warnings.append(f"{name} missing")
            return None
        try:
            return json.loads(p.read_text(encoding="utf-8"))
        except Exception as e:  # noqa: BLE001
            errors.append(f"{name} invalid JSON: {e}")
            return None

    pages = read("pages.json")
    if pages is not None:
        ids: set[str] = set()
        for page in pages.get("pages", []):
            pid = str(page.get("id") or "")
            if not pid:
                errors.append("page id missing")
                continue
            if pid in ids:
                errors.append(f"duplicate page id: {pid}")
            ids.add(pid)
            rules = (page.get("required") or []) + (page.get("any_of") or [])
            if not rules:
                errors.append(f"{pid}: no rules")
            for r in rules:
                asset = asset_root / str(r.get("asset") or "")
                if not asset.is_file():
                    errors.append(f"{pid}: missing asset {r.get('asset')}")
                roi = r.get("roi")
                if roi is not None and (not isinstance(roi, list) or len(roi) != 4):
                    errors.append(f"{pid}: invalid roi {roi}")
                if not (0 <= float(r.get("threshold", 0.8)) <= 1):
                    errors.append(f"{pid}: threshold out of range")

    actions = read("actions.json")
    action_ids: set[str] = set()
    if actions is not None:
        for a in actions.get("actions", []):
            aid = str(a.get("id") or "")
            if not aid:
                errors.append("action id missing")
                continue
            if aid in action_ids:
                errors.append(f"duplicate action id: {aid}")
            action_ids.add(aid)
            kind = a.get("kind")
            if kind not in ("tap", "back", "swipe"):
                errors.append(f"{aid}: unsupported kind {kind}")
            tgt = a.get("target") or {}
            if kind == "tap":
                if not (asset_root / str(tgt.get("asset") or "")).is_file():
                    errors.append(f"{aid}: missing target asset")
                for key in ("roi", "roi_back"):
                    if tgt.get(key) is not None and (not isinstance(tgt[key], list) or len(tgt[key]) != 4):
                        errors.append(f"{aid}: invalid {key}")
            if kind == "swipe":
                sw = tgt.get("swipe") if isinstance(tgt.get("swipe"), dict) else tgt
                rect = sw.get("rect")
                if not rect or len(rect) != 4:
                    errors.append(f"{aid}: swipe rect required")
                else:
                    x, y, w, h = rect
                    for ptname in ("from", "to"):
                        pt = sw.get(ptname)
                        if not pt or len(pt) != 2 or not (x <= pt[0] <= x + w and y <= pt[1] <= y + h):
                            errors.append(f"{aid}: swipe {ptname} outside rect")

    playbooks = read("playbooks.json")
    if playbooks is not None:
        ids = set()
        for pb in playbooks.get("playbooks", []):
            pid = str(pb.get("id") or "")
            if pid in ids:
                errors.append(f"duplicate playbook id: {pid}")
            ids.add(pid)
            if not pb.get("require_approval", True):
                errors.append(f"{pid}: require_approval must be true")
            if not pb.get("abort_on_unknown", True):
                errors.append(f"{pid}: abort_on_unknown must be true")
            if int(pb.get("max_retries", 0)) != 0:
                errors.append(f"{pid}: automatic retry not enabled")
            for s in pb.get("steps", []):
                if s.get("action_id") not in action_ids:
                    errors.append(f"{pid}: step action not allowlisted: {s.get('action_id')}")
            if int(pb.get("max_steps", len(pb.get("steps", [])))) < len(pb.get("steps", [])):
                errors.append(f"{pid}: max_steps smaller than steps")

    serials = discover_accounts(oas_root)
    by_serial: dict[str, list[str]] = {}
    for acc, serial in serials.items():
        by_serial.setdefault(serial, []).append(acc)
    for serial, accs in by_serial.items():
        if len(accs) > 1:
            warnings.append(f"serial {serial} shared by {sorted(accs)}")
    if not serials:
        warnings.append("no accounts discovered from OAS config")
    return {
        "ok": not errors,
        "errors": errors,
        "warnings": warnings,
        "accounts": serials,
        "assets": str(asset_root),
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--asset-root", default=settings.ASSET_ROOT)
    ap.add_argument("--oas-root", default=settings.OAS_ROOT)
    args = ap.parse_args()
    res = validate(args.asset_root, args.oas_root)
    print(json.dumps(res, ensure_ascii=False, indent=2))
    sys.exit(0 if res["ok"] else 1)


if __name__ == "__main__":
    main()
