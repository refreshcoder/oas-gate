"""Configured single-step actions.

Only actions listed in assets/actions.json can be proposed. A proposal is
not executed until a human approval record says approved; execution is still
guarded by mode/actions-enabled/safety checks in RunnerService.
"""
from __future__ import annotations

import json
import random
from dataclasses import dataclass
from pathlib import Path

from .device import Frame
from .perception import _gray, match_template


@dataclass
class ActionSpec:
    id: str
    page: str
    kind: str
    risk: str
    target: dict
    expect: dict
    requires_approval: bool = True
    source: str = ""


class ActionRegistry:
    def __init__(self, asset_root: str | Path):
        self.asset_root = Path(asset_root)
        self.actions: dict[str, ActionSpec] = {}
        self.load_error: str | None = None
        self._load()

    def _load(self) -> None:
        path = self.asset_root / "actions.json"
        if not path.exists():
            self.load_error = "actions.json not found"
            return
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            for raw in data.get("actions", []):
                spec = ActionSpec(
                    id=str(raw["id"]),
                    page=str(raw["page"]),
                    kind=str(raw.get("kind", "tap")),
                    risk=str(raw.get("risk", "low")),
                    target=dict(raw.get("target") or {}),
                    expect=dict(raw.get("expect") or {}),
                    requires_approval=bool(raw.get("requires_approval", True)),
                    source=str(raw.get("source", "")),
                )
                if not spec.id or spec.kind not in ("tap", "back", "swipe"):
                    raise ValueError(f"invalid action: {raw.get('id')}")
                self.actions[spec.id] = spec
        except Exception as e:  # noqa: BLE001
            self.load_error = f"invalid actions.json: {e}"
            self.actions = {}

    def get(self, action_id: str) -> ActionSpec | None:
        return self.actions.get(action_id)

    def list(self) -> list[dict]:
        return [{
            "id": a.id, "page": a.page, "kind": a.kind, "risk": a.risk,
            "requires_approval": a.requires_approval, "source": a.source,
            "expect": a.expect,
        } for a in self.actions.values()]

    def resolve(self, action_id: str, frame: Frame, page: str) -> dict | None:
        spec = self.get(action_id)
        if spec is None or spec.page != page:
            return None
        if spec.kind == "back":
            return {"action_id": spec.id, "kind": "back", "point": None,
                    "score": 1.0, "risk": spec.risk, "expect": spec.expect,
                    "rect": None}
        if spec.kind == "swipe":
            sw = spec.target.get("swipe") if isinstance(spec.target.get("swipe"), dict) else spec.target
            rect = sw.get("rect")
            if not rect or len(rect) != 4:
                return None
            x, y, w, h = [int(v) for v in rect]
            if w <= 0 or h <= 0 or x < 0 or y < 0 or x + w > 4096 or y + h > 4096:
                return None
            def _pt(name):
                v = sw.get(name)
                if not v or len(v) != 2:
                    return None
                px, py = int(v[0]), int(v[1])
                if not (x <= px <= x + w and y <= py <= y + h):
                    return None
                return [px, py]
            p1, p2 = _pt("from"), _pt("to")
            if p1 is None or p2 is None:
                return None
            dur = max(100, min(3000, int(sw.get("duration_ms") or 300)))
            return {"action_id": spec.id, "kind": "swipe", "point": None,
                    "swipe": {"x1": p1[0], "y1": p1[1], "x2": p2[0], "y2": p2[1],
                              "duration_ms": dur},
                    "score": 1.0, "risk": spec.risk, "expect": spec.expect,
                    "rect": [x, y, w, h]}
        tgt = spec.target
        asset = self.asset_root / str(tgt.get("asset") or "")
        try:
            from PIL import Image
            tpl = Image.open(asset).convert("RGBA")
        except Exception:  # noqa: BLE001
            return None
        score, rect = match_template(frame.image, tpl, tgt.get("roi"), tgt.get("roi_back"))
        threshold = float(tgt.get("threshold", 0.8))
        if score < threshold or not rect:
            return None
        x, y, w, h = rect
        # Keep the click inside the matched target rectangle; small jitter is
        # allowed within the safe rectangle, never outside it.
        jitter = 6
        cx = x + w // 2 + random.randint(-jitter, jitter)
        cy = y + h // 2 + random.randint(-jitter, jitter)
        cx = max(x + 2, min(x + w - 2, cx))
        cy = max(y + 2, min(y + h - 2, cy))
        return {"action_id": spec.id, "kind": "tap", "point": [int(cx), int(cy)],
                "score": round(score, 4), "risk": spec.risk,
                "expect": spec.expect, "rect": rect}
