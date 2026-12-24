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
    rect: list[int] | None = None


@dataclass
class PageResult:
    page: str = "page_unknown"
    confidence: float = 0.0
    priority: int = 0
    blocking: bool = False
    matches: list[Match] = field(default_factory=list)
    unknown_reason: str | None = None


def _gray(image: Image.Image) -> Image.Image:
    return image.convert("L")


def match_template(frame: Image.Image, template: Image.Image,
                   roi: list[int] | None = None,
                   roi_back: list[int] | None = None) -> tuple[float, list[int] | None]:
    """Mean absolute difference score in [0,1], higher is better.

    This is a deliberately simple Phase-1 matcher. It is not a replacement
    for calibrated OpenCV normalized correlation; it lets the observer run
    without adding OpenCV to the gateway image.
    """
    img = _gray(frame)
    tpl = _gray(template)
    # Prefer OpenCV normalized correlation when available. OAS defines both
    # roi_front (template anchor / expected location) and roi_back (search
    # area); using roi_back preserves the original OAS behavior.
    try:
        import cv2  # type: ignore
        import numpy as np  # type: ignore
        search = img
        offset_x = offset_y = 0
        if roi_back:
            x, y, w, h = [int(v) for v in roi_back]
            if w <= 0 or h <= 0 or x < 0 or y < 0 or x + w > img.width or y + h > img.height:
                return 0.0, None
            search = img.crop((x, y, x + w, y + h))
            offset_x, offset_y = x, y
        arr = np.asarray(search, dtype=np.uint8)
        tarr = np.asarray(tpl, dtype=np.uint8)
        if arr.shape[0] < tarr.shape[0] or arr.shape[1] < tarr.shape[1]:
            return 0.0, None
        res = cv2.matchTemplate(arr, tarr, cv2.TM_CCOEFF_NORMED)
        score = float(np.nan_to_num(np.max(res), nan=0.0, posinf=0.0, neginf=0.0))
        _, _, _, max_loc = cv2.minMaxLoc(res)
        return (max(0.0, min(1.0, score)),
                [offset_x + int(max_loc[0]), offset_y + int(max_loc[1]),
                 int(tarr.shape[1]), int(tarr.shape[0])])
    except Exception:
        pass
    # Pillow fallback for test environments without numpy/opencv. It uses
    # the expected ROI; this is intentionally conservative and does not
    # scan the whole frame.
    if roi:
        x, y, w, h = [int(v) for v in roi]
        if w <= 0 or h <= 0 or x < 0 or y < 0 or x + w > img.width or y + h > img.height:
            return 0.0, None
        crop = img.crop((x, y, x + w, y + h))
    else:
        # Without cv2 and without an explicit anchor ROI, do not guess a
        # location; treat as unknown.
        return 0.0, None
    if crop.size != tpl.size:
        crop = crop.resize(tpl.size)
    diff = ImageChops.difference(crop, tpl)
    mean = ImageStat.Stat(diff).mean[0]
    score = max(0.0, min(1.0, 1.0 - mean / 255.0))
    return score, [int(roi[0]), int(roi[1]), int(roi[2]), int(roi[3])] if roi else None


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
        results: list[tuple[int, float, str, list[Match]]] = []
        for spec in self.pages:
            pid = str(spec.get("id") or "")
            req = spec.get("required") or []
            any_req = spec.get("any_of") or []
            if not pid or (not req and not any_req):
                continue
            matches: list[Match] = []
            req_ok = True
            req_conf = 1.0
            for rule in req:
                tpl = self._asset(str(rule.get("asset") or ""))
                if tpl is None:
                    req_ok = False
                    break
                score, rect = match_template(
                    frame.image, tpl, rule.get("roi"), rule.get("roi_back"))
                threshold = float(rule.get("threshold", 0.85))
                matches.append(Match(str(rule.get("id") or rule.get("asset")), score,
                                     rule.get("roi"), rect))
                req_conf = min(req_conf, score)
                if score < threshold:
                    req_ok = False
                    break
            if not req_ok:
                continue
            any_conf = 1.0
            if any_req:
                any_conf = 0.0
                for rule in any_req:
                    tpl = self._asset(str(rule.get("asset") or ""))
                    if tpl is None:
                        continue
                    score, rect = match_template(
                        frame.image, tpl, rule.get("roi"), rule.get("roi_back"))
                    threshold = float(rule.get("threshold", 0.85))
                    matches.append(Match(str(rule.get("id") or rule.get("asset")), score,
                                         rule.get("roi"), rect))
                    if score >= threshold:
                        any_conf = max(any_conf, score)
                if any_conf <= 0.0:
                    continue
            conf = min(req_conf, any_conf)
            results.append((int(spec.get("priority") or 50), conf, pid, matches))
        if not results:
            return PageResult(unknown_reason="no page matched")
        # OAS page priority wins first; confidence breaks ties. Different
        # pages at the same priority with nearly equal confidence are
        # ambiguous and must be treated as unknown.
        results.sort(key=lambda x: (x[0], x[1]), reverse=True)
        if (len(results) > 1 and results[0][0] == results[1][0]
                and results[0][1] - results[1][1] < 0.03):
            return PageResult(unknown_reason="ambiguous page match",
                              matches=results[0][3])
        priority, conf, pid, matches = results[0]
        blocking = bool(next(
            (p.get("blocking") for p in self.pages if p.get("id") == pid), False
        )) or pid.startswith(("page_warning", "page_verification",
                              "page_captcha", "page_limit"))
        return PageResult(page=pid, confidence=round(conf, 4),
                          priority=priority, blocking=blocking, matches=matches)
