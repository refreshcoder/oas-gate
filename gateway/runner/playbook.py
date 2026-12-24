"""Declarative, approval-gated Playbook definitions.

Phase 3 scope: one action per step, every step requires human approval, no
automatic retry/restart, unknown/blocking pages pause safety, and all limits
are enforced before proposing the next step.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class StepSpec:
    action_id: str
    expect_page: str = ""
    optional: bool = False


@dataclass
class PlaybookSpec:
    id: str
    mode: str = "assist"
    steps: list[StepSpec] = field(default_factory=list)
    max_steps: int = 0
    max_duration_s: int = 60
    max_retries: int = 0
    require_approval: bool = True
    abort_on_unknown: bool = True


class PlaybookRegistry:
    def __init__(self, asset_root: str | Path):
        self.asset_root = Path(asset_root)
        self.playbooks: dict[str, PlaybookSpec] = {}
        self.load_error: str | None = None
        self._load()

    def _load(self) -> None:
        path = self.asset_root / "playbooks.json"
        if not path.exists():
            self.load_error = "playbooks.json not found"
            return
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            for raw in data.get("playbooks", []):
                pid = str(raw.get("id") or "").strip()
                if not pid:
                    raise ValueError("playbook id required")
                if not raw.get("require_approval", True):
                    raise ValueError(f"{pid}: require_approval must be true")
                if not raw.get("abort_on_unknown", True):
                    raise ValueError(f"{pid}: abort_on_unknown must be true")
                max_retries = int(raw.get("max_retries", 0))
                if max_retries != 0:
                    raise ValueError(f"{pid}: automatic retry is not enabled")
                steps = []
                for s in raw.get("steps", []):
                    aid = str(s.get("action_id") or "").strip()
                    if not aid:
                        raise ValueError(f"{pid}: step action_id required")
                    steps.append(StepSpec(
                        action_id=aid,
                        expect_page=str(s.get("expect_page") or ""),
                        optional=bool(s.get("optional", False)),
                    ))
                max_steps = int(raw.get("max_steps", len(steps)))
                if max_steps < len(steps):
                    raise ValueError(f"{pid}: max_steps is smaller than steps")
                max_duration_s = int(raw.get("max_duration_s", 60))
                if max_duration_s <= 0:
                    raise ValueError(f"{pid}: max_duration_s must be positive")
                self.playbooks[pid] = PlaybookSpec(
                    id=pid, mode=str(raw.get("mode") or "assist"),
                    steps=steps, max_steps=max_steps,
                    max_duration_s=max_duration_s,
                    max_retries=max_retries, require_approval=True,
                    abort_on_unknown=True)
        except Exception as e:  # noqa: BLE001
            self.load_error = f"invalid playbooks.json: {e}"
            self.playbooks = {}

    def get(self, playbook_id: str) -> PlaybookSpec | None:
        return self.playbooks.get(playbook_id)

    def list(self) -> list[dict]:
        return [{
            "id": p.id, "mode": p.mode,
            "steps": [{"action_id": s.action_id,
                       "expect_page": s.expect_page,
                       "optional": s.optional} for s in p.steps],
            "max_steps": p.max_steps,
            "max_duration_s": p.max_duration_s,
            "max_retries": p.max_retries,
            "require_approval": p.require_approval,
            "abort_on_unknown": p.abort_on_unknown,
        } for p in self.playbooks.values()]
