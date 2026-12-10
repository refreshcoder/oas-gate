"""从「未知界面」错误截图里学习一个关闭按钮模板。

流程（方案 B：模板学习，不做点击）：
1. 找到该账号最近一次带截图的 error（优先 UNKNOWN_SCREEN）；
2. 把最后一张截图交给视觉模型，要求它框出**安全的关闭/返回按钮**；
3. 校验 bbox（尺寸、面积、风险标签、黑名单），从截图上裁剪模板；
4. 写入 OAS 的 `tasks/GameUi/additional/learned/`，由 navigator 动态加载。

这样 OAS 下一次遇到同类弹窗时，`DEFAULT_UNKNOWN_CLOSERS` 里已经多了一个模板，
自己就能关掉，不需要给 AI 点击权限。
"""
from __future__ import annotations

import base64
import json
import re
import sqlite3
import time
from pathlib import Path

from engine import ai_ops, screens
from engine.store import DB

SYSTEM_UI = """你是 OAS（阴阳师脚本）的 UI 修复助手。
用户会给你一张脚本卡住时的游戏截图。请找出一个**能安全关闭/离开当前弹窗**的按钮：
关闭 X、返回、确定、取消、跳过、知道了 等。
绝对不要选择会消耗资源、购买、充值、挑战、进入副本、召唤/抽卡的按钮。

只输出一个 JSON 对象，不要 markdown：
{"found": true/false, "bbox": [x1, y1, x2, y2], "label": "<按钮文字或图标描述>",
 "confidence": <0..1>, "risk": "safe"|"unsafe", "reason": "<一句话>"}

bbox 用相对截图宽高的 0..1 小数，只框按钮本身，不要框整个弹窗或整屏。
找不到安全按钮时 found=false、risk=unsafe。"""

BLACKLIST = re.compile(r"购买|充值|消耗|挑战|进入|召唤|抽卡|十连|确定购买|立即购买|挑战副本")
MIN_SIDE = 8
MAX_SIDE = 320
MAX_AREA = 0.06


def learned_dir(oas_root: str | Path) -> Path:
    return Path(oas_root) / "tasks/GameUi/additional/learned"


def _latest_screen(acc: str, oas_root: Path, prefer: str | None = None) -> Path | None:
    if prefer:
        d = screens.resolve_path(str(prefer), oas_root)
        if d and d.is_dir():
            pngs = sorted(d.glob("*.png"))
            if pngs:
                return pngs[-1]
    con = sqlite3.connect(DB)
    rows = con.execute(
        "SELECT payload FROM events WHERE acc=? AND type='error' ORDER BY seq DESC LIMIT 80",
        (acc,),
    ).fetchall()
    con.close()
    for (pl,) in rows:
        try:
            d = json.loads(pl).get("data") or {}
        except Exception:  # noqa: BLE001
            continue
        raw = d.get("screen_dir")
        if not raw:
            continue
        dpath = screens.resolve_path(str(raw), oas_root)
        if not dpath or not dpath.is_dir():
            continue
        pngs = sorted(dpath.glob("*.png"))
        if pngs:
            return pngs[-1]
    return None


def _parse_json(raw: str) -> dict | None:
    text = (raw or "").strip()
    if text.startswith("```"):
        text = text.strip("`")
        if text.lower().startswith("json"):
            text = text[4:]
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        obj = json.loads(text[start:end + 1])
    except Exception:  # noqa: BLE001
        return None
    return obj if isinstance(obj, dict) else None


def _validate(obj: dict, img_w: int, img_h: int) -> tuple[bool, str, tuple[int, int, int, int] | None]:
    if not obj.get("found"):
        return False, "模型没有找到安全的关闭按钮", None
    if str(obj.get("risk") or "").lower() != "safe":
        return False, "模型标记为不安全", None
    try:
        conf = float(obj.get("confidence") or 0)
    except Exception:  # noqa: BLE001
        conf = 0.0
    if conf < 0.5:
        return False, f"置信度过低（{conf:.2f}）", None
    label = str(obj.get("label") or "")
    if BLACKLIST.search(label):
        return False, f"按钮疑似危险：{label}", None
    bbox = obj.get("bbox")
    if not isinstance(bbox, (list, tuple)) or len(bbox) != 4:
        return False, "bbox 格式不对", None
    try:
        x1, y1, x2, y2 = [float(v) for v in bbox]
    except Exception:  # noqa: BLE001
        return False, "bbox 不是数字", None
    if not (0 <= x1 < x2 <= 1 and 0 <= y1 < y2 <= 1):
        return False, "bbox 越界或顺序错误", None
    px1, py1, px2, py2 = (int(x1 * img_w), int(y1 * img_h), int(x2 * img_w), int(y2 * img_h))
    w, h = px2 - px1, py2 - py1
    if w < MIN_SIDE or h < MIN_SIDE:
        return False, f"按钮太小（{w}x{h}）", None
    if w > MAX_SIDE or h > MAX_SIDE:
        return False, f"按钮太大（{w}x{h}）", None
    if (w * h) > MAX_AREA * img_w * img_h:
        return False, "框选面积过大，可能不是单个按钮", None
    if not (0.2 <= w / max(1, h) <= 5.0):
        return False, "框选比例不像按钮", None
    return True, "ok", (px1, py1, px2, py2)


def learn(acc: str, oas_root: str | Path, *, api_key: str, model: str, base_url: str,
          timeout: float = 30.0, label_hint: str = "", screen_dir: str | None = None) -> dict:
    """从错误截图学习模板。返回 {ok, ...}；失败不抛异常。"""
    root = Path(oas_root)
    shot = _latest_screen(acc, root, prefer=screen_dir)
    if not shot:
        return {"ok": False, "error": "没有找到该账号带截图的错误记录"}

    enc = screens.encode(shot)
    if not enc:
        return {"ok": False, "error": "截图读取失败"}
    mime, b64 = enc

    try:
        from PIL import Image, ImageStat
    except Exception:  # noqa: BLE001
        return {"ok": False, "error": "网关缺少 Pillow，无法裁剪模板"}

    im = Image.open(shot).convert("RGB")
    img_w, img_h = im.size

    prompt = ("游戏卡在未知界面，截图如下。请找出能安全关闭这个弹窗的按钮。"
              + (f"\n已知提示：{label_hint}" if label_hint else ""))
    try:
        raw = ai_ops.call_model(api_key, model, prompt, images=[(mime, b64)],
                                base_url=base_url, timeout=timeout,
                                system=SYSTEM_UI, max_tokens=1500)
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": f"调用模型失败：{type(e).__name__}: {str(e)[:120]}"}

    obj = _parse_json(raw)
    if not obj:
        return {"ok": False, "error": f"模型输出不是 JSON：{str(raw)[:120]}"}

    ok, why, box = _validate(obj, img_w, img_h)
    if not ok:
        return {"ok": False, "error": why, "model": obj}

    x1, y1, x2, y2 = box
    crop = im.crop((x1, y1, x2, y2))
    # 纯色/纯黑的框没有匹配价值，直接拒绝
    try:
        std = ImageStat.Stat(crop).stddev
        if max(std) < 2.0:
            return {"ok": False, "error": "框选区域几乎是纯色，不像按钮"}
    except Exception:  # noqa: BLE001
        pass

    out_dir = learned_dir(root)
    out_dir.mkdir(parents=True, exist_ok=True)
    stem = f"learned_{re.sub(r'[^A-Za-z0-9_-]', '_', acc)}_{time.strftime('%Y%m%d_%H%M%S')}"
    png = out_dir / f"{stem}.png"
    meta = out_dir / f"{stem}.json"
    crop.save(png, format="PNG")
    info = {
        "template": png.name,
        "label": str(obj.get("label") or ""),
        "confidence": round(float(obj.get("confidence") or 0), 3),
        "bbox": [round(v, 4) for v in (x1 / img_w, y1 / img_h, x2 / img_w, y2 / img_h)],
        "reason": str(obj.get("reason") or ""),
        "acc": acc,
        "source": shot.name,
        "screenshot": str(shot),
        "created_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "size": [img_w, img_h],
        "crop": [x1, y1, x2, y2],
    }
    meta.write_text(json.dumps(info, ensure_ascii=False, indent=2), encoding="utf-8")
    return {"ok": True, **info, "path": str(png)}


def list_learned(oas_root: str | Path) -> list[dict]:
    d = learned_dir(oas_root)
    if not d.is_dir():
        return []
    out = []
    for p in sorted(d.glob("*.json"), reverse=True):
        try:
            out.append(json.loads(p.read_text(encoding="utf-8")))
        except Exception:  # noqa: BLE001
            continue
    return out
