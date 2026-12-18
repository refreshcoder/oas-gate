"""Phase 1 page recognition using Pillow-only template scores.

The interface is intentionally small and replaceable by OpenCV/RapidOCR later.
No OCR or VLM is required for the first observe-only phase.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

from PIL import Image, ImageChops, ImageStat

from .device import Frame


@dataclass
class Match:
    id: str
    score: float
    roi: list[int] | None = None


@dataclass
class PageResult:
    page: str = "page_unknown"
    confidence: float = 0.0
    matches: list[Match] = field(default_factory=list)
    unknown_reason: str | None = None


def _gray(image: Image.Image) -> Image.Image:
    return image.convert("L")


def _template_score(frame: Image.Image, template: Image.Image,
                    roi: list[int] | None) -> float:
    """Mean absolute difference score in [0,1], higher is better.

    This is a deliberately simple Phase-1 matcher. It is not a replacement
    for calibrated OpenCV normalized correlation; it lets the observer run
    without adding OpenCV to the gateway image.
    """
    img = _gray(frame)
    if roi:
        x, y, w, h = [int(v) for v in roi]
        if w <= 0 or h <= 0 or x < 0 or y < 0 or x + w > img.width or y + h > img.height:
            return 0.0
        crop = img.crop((x, y, x + w, y + h))
    else:
        crop = img
    tpl = _gray(template)
    if crop.size != tpl.size:
        crop = crop.resize(tpl.size)
    diff = ImageChops.difference(crop, tpl)
    mean = ImageStat.Stat(diff).mean[0]
    return max(0.0, min(1.0, 1.0 - mean / 255.0))


class PageClassifier:
    """Load ``assets/pages.json`` and classify a Frame.

    Unknown/missing assets are not fatal: the result is page_unknown with a
    reason, which is the safe outcome for observe mode.
    """

    def __init__(self, asset_root: str | Path):
        self.asset_root = Path(asset_root)
        self.pages: list[dict] = []
        self.load_error: str | None = None
        self._load()

    def _load(self) -> None:
        path = self.asset_root / "pages.json"
        if not path.exists():
            self.load_error = "pages.json not found"
            return
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            pages = data.get("pages") if isinstance(data, dict) else data
            if not isinstance(pages, list):
                raise ValueError("pages must be a list")
            self.pages = pages
        except Exception as e:  # noqa: BLE001
            self.load_error = f"invalid pages.json: {e}"
            self.pages = []

    def _asset(self, rel: str) -> Image.Image | None:
        p = Path(rel)
        if not p.is_absolute():
            p = self.asset_root / p
        try:
            img = Image.open(p)
            img.load()
            return img.convert("RGBA")
        except Exception:  # noqa: BLE001
            return None

    def classify(self, frame: Frame) -> PageResult:
        if not self.pages:
            return PageResult(unknown_reason=self.load_error or "no page rules")
        results: list[tuple[float, str, list[Match]]] = []
        for spec in self.pages:
            pid = str(spec.get("id") or "")
            req = spec.get("required") or []
            if not pid or not req:
                continue
            matches: list[Match] = []
            ok = True
            conf = 1.0
            for rule in req:
                tpl = self._asset(str(rule.get("asset") or ""))
                if tpl is None:
                    ok = False
                    break
                score = _template_score(frame.image, tpl, rule.get("roi"))
                threshold = float(rule.get("threshold", 0.85))
                matches.append(Match(str(rule.get("id") or rule.get("asset")), score,
                                     rule.get("roi")))
                conf = min(conf, score)
                if score < threshold:
                    ok = False
            if ok:
                results.append((conf, pid, matches))
        if not results:
            return PageResult(unknown_reason="no page matched")
        results.sort(key=lambda x: x[0], reverse=True)
        if len(results) > 1 and results[0][0] - results[1][0] < 0.03:
            return PageResult(unknown_reason="ambiguous page match",
                              matches=results[0][2])
        conf, pid, matches = results[0]
        return PageResult(page=pid, confidence=round(conf, 4), matches=matches)
