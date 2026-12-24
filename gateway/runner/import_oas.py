"""Import OAS page definitions/assets without re-calibrating them.

Usage (on a host that has the OAS source tree):

    python -m runner.import_oas --oas-root /mnt/.../OnmyojiAutoScript \
        --asset-root gateway/runner/assets

Only pages whose recognizer is a RuleImage, any_of(RuleImage...), or
all_of(RuleImage...) are imported. Click rules and hooks are ignored: actions
must be declared separately in actions.json and manually approved.
"""
from __future__ import annotations

import argparse
import ast
import json
import shutil
from pathlib import Path


def _literal(node):
    try:
        return ast.literal_eval(node)
    except Exception:  # noqa: BLE001
        return None


def _load_asset_rules(oas_root: Path) -> dict[tuple[str, str], dict]:
    rules: dict[tuple[str, str], dict] = {}
    for fp in sorted(oas_root.glob("tasks/**/assets.py")):
        try:
            tree = ast.parse(fp.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            continue
        for node in tree.body:
            if not isinstance(node, ast.ClassDef):
                continue
            cls = node.name
            for stmt in node.body:
                if not isinstance(stmt, ast.Assign) or len(stmt.targets) != 1:
                    continue
                target = stmt.targets[0]
                if not isinstance(target, ast.Name) or not isinstance(stmt.value, ast.Call):
                    continue
                call = stmt.value
                if not (isinstance(call.func, ast.Name) and call.func.id == "RuleImage"):
                    continue
                kw = {k.arg: k.value for k in call.keywords if k.arg}
                roi = _literal(kw["roi_front"]) if "roi_front" in kw else None
                roi_back = _literal(kw["roi_back"]) if "roi_back" in kw else None
                threshold = _literal(kw["threshold"]) if "threshold" in kw else 0.8
                file_ = _literal(kw["file"]) if "file" in kw else None
                method = _literal(kw["method"]) if "method" in kw else ""
                if not (roi and roi_back and file_ and isinstance(threshold, (int, float))):
                    continue
                rules[(cls, target.id)] = {
                    "roi": list(roi), "roi_back": list(roi_back),
                    "threshold": float(threshold), "file": str(file_),
                    "method": str(method),
                }
    return rules


def _refs(expr: ast.expr) -> tuple[str, list[tuple[str, str]]]:
    """Return (mode, [(class, var), ...]) for supported OAS expressions."""
    if isinstance(expr, ast.Call) and isinstance(expr.func, ast.Name) and expr.func.id in ("any_of", "all_of"):
        mode = "any_of" if expr.func.id == "any_of" else "required"
        out = []
        for arg in expr.args:
            if (isinstance(arg, ast.Attribute) and isinstance(arg.value, ast.Name)):
                out.append((arg.value.id, arg.attr))
        return mode, out
    if isinstance(expr, ast.Attribute) and isinstance(expr.value, ast.Name):
        return "required", [(expr.value.id, expr.attr)]
    return "", []


def _load_pages(oas_root: Path, rules: dict[tuple[str, str], dict]) -> list[dict]:
    fp = oas_root / "tasks/GameUi/default_pages.py"
    tree = ast.parse(fp.read_text(encoding="utf-8"))
    pages: list[dict] = []
    for node in tree.body:
        if not isinstance(node, ast.Assign) or len(node.targets) != 1:
            continue
        target = node.targets[0]
        if not isinstance(target, ast.Name) or not target.id.startswith("page_"):
            continue
        if not isinstance(node.value, ast.Call):
            continue
        call = node.value
        if not (isinstance(call.func, ast.Name) and call.func.id == "Page") or not call.args:
            continue
        mode, refs = _refs(call.args[0])
        if not mode or not refs:
            continue
        priority = 50
        for kw in call.keywords:
            if kw.arg == "priority" and isinstance(kw.value, ast.Constant) and isinstance(kw.value.value, int):
                priority = max(1, min(100, kw.value.value))
        page_rules = []
        for cls, var in refs:
            r = rules.get((cls, var))
            if not r:
                continue
            page_rules.append({
                "id": var,
                "asset": "",  # filled after copying
                "roi": r["roi"], "roi_back": r["roi_back"],
                "threshold": r["threshold"], "source": f"{cls}.{var}",
                "_src": r["file"], "_method": r["method"],
            })
        if not page_rules:
            continue
        pages.append({
            "id": target.id,
            "priority": priority,
            "mode": mode,
            "rules": page_rules,
        })
    return pages


def _load_transition_candidates(oas_root: Path,
                                rules: dict[tuple[str, str], dict]) -> list[dict]:
    """Extract page.connect(target, ActionAsset, ...) edges as review-only
    action candidates. Nothing here is added to actions.json automatically."""
    fp = oas_root / "tasks/GameUi/default_pages.py"
    tree = ast.parse(fp.read_text(encoding="utf-8"))
    out: list[dict] = []
    seen: set[tuple[str, str, str, str]] = set()
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        f = node.func
        if not (isinstance(f, ast.Attribute) and f.attr == "connect"
                and isinstance(f.value, ast.Name)):
            continue
        source = f.value.id
        if not source.startswith("page_") or len(node.args) < 2:
            continue
        dest = node.args[0]
        if not (isinstance(dest, ast.Name) and dest.id.startswith("page_")):
            continue
        action = node.args[1]
        if not (isinstance(action, ast.Attribute)
                and isinstance(action.value, ast.Name)):
            continue
        cls, var = action.value.id, action.attr
        rule = rules.get((cls, var))
        if not rule:
            continue
        key = (source, dest.id, cls, var)
        if key in seen:
            continue
        seen.add(key)
        out.append({
            "id": f"{source}->{dest.id}:{var}",
            "page": source,
            "expect_page": dest.id,
            "kind": "tap",
            "risk": "unreviewed",
            "requires_approval": True,
            "source": f"{cls}.{var}",
            "method": rule["method"],
            "roi": rule["roi"],
            "roi_back": rule["roi_back"],
            "threshold": rule["threshold"],
            "_src": rule["file"],
        })
    out.sort(key=lambda x: (x["page"], x["expect_page"], x["source"]))
    return out


def import_oas(oas_root: Path, asset_root: Path, only: set[str] | None = None) -> dict:
    rules = _load_asset_rules(oas_root)
    pages = _load_pages(oas_root, rules)
    transitions = _load_transition_candidates(oas_root, rules)
    if only:
        pages = [p for p in pages if p["id"] in only]
    old = {}
    cfg_path = asset_root / "pages.json"
    if cfg_path.exists():
        try:
            old_data = json.loads(cfg_path.read_text(encoding="utf-8"))
            old = {p["id"]: p for p in old_data.get("pages", []) if p.get("id")}
        except Exception:  # noqa: BLE001
            old = {}
    out_pages: list[dict] = []
    for page in pages:
        pid = page["id"]
        copied = []
        for r in page["rules"]:
            src = (oas_root / str(r["_src"]).lstrip("./")).resolve()
            if not src.is_file():
                continue
            dst = asset_root / "oas_pages" / pid / f"{r['id']}.png"
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)
            r["asset"] = str(dst.relative_to(asset_root)).replace("\\", "/")
            copied.append(r)
        if not copied:
            continue
        clean = [{
            "id": r["id"], "asset": r["asset"], "roi": r["roi"],
            "roi_back": r["roi_back"], "threshold": r["threshold"],
            "source": r["source"],
        } for r in copied]
        entry = {"id": pid, "priority": page["priority"]}
        if page["mode"] == "any_of":
            entry["any_of"] = clean
        else:
            entry["required"] = clean
        out_pages.append(entry)
    generated_ids = {p["id"] for p in out_pages}
    # Keep hand-maintained pages (currently page_mail) that OAS does not
    # define; generated pages replace same-id entries.
    for pid, entry in old.items():
        if pid not in generated_ids:
            # Preserve manually curated entries as well, unless they clash
            # with a generated OAS page.
            out_pages.append(entry)
    out_pages.sort(key=lambda p: (-int(p.get("priority") or 50), p["id"]))
    data = {
        "_note": "Generated from OAS assets.py/default_pages.py; ROIs/thresholds are OAS values. No recalibration.",
        "pages": out_pages,
    }
    cfg_path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    # Candidate actions are for human review only. They are never merged into
    # actions.json by the importer.
    candidates: list[dict] = []
    for c in transitions:
        if only and c["page"] not in only:
            continue
        src = (oas_root / str(c["_src"]).lstrip("./")).resolve()
        if not src.is_file():
            continue
        dst = asset_root / "oas_actions" / c["page"] / f"{c['source'].split('.')[-1]}.png"
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)
        rel = str(dst.relative_to(asset_root)).replace("\\", "/")
        clean = {k: v for k, v in c.items() if not k.startswith("_")}
        clean["target"] = {
            "asset": rel, "roi": c["roi"], "roi_back": c["roi_back"],
            "threshold": c["threshold"],
        }
        for k in ("roi", "roi_back", "threshold", "method"):
            clean.pop(k, None)
        candidates.append(clean)
    (asset_root / "actions_candidates.json").write_text(json.dumps({
        "_note": "Review-only transition candidates from OAS default_pages.py. "
                 "Not loaded by ActionRegistry; copy approved entries into actions.json manually.",
        "actions": candidates,
    }, ensure_ascii=False, indent=2), encoding="utf-8")
    return {"rules": len(rules), "pages": len(out_pages),
            "candidates": len(candidates),
            "asset_root": str(asset_root)}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--oas-root", default="/app/OnmyojiAutoScript")
    ap.add_argument("--asset-root", default="gateway/runner/assets")
    ap.add_argument("--only", default="", help="comma-separated page ids")
    args = ap.parse_args()
    only = {x.strip() for x in args.only.split(",") if x.strip()} or None
    result = import_oas(Path(args.oas_root), Path(args.asset_root), only)
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
