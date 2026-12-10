"""UI 学习（方案 B）：从错误截图裁剪关闭按钮模板，写 OAS learned 目录。

不依赖真实模型：call_model 被替换成固定 JSON。重点锁三件事：
1. bbox 合法性（越界/过大/黑名单按钮要拒绝）；
2. 裁剪出的 PNG 尺寸与 bbox 一致；
3. 元数据落盘，供 OAS 的 learned_closers() 加载。
"""
import json
import os
import sqlite3
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.setdefault("OAS_TZ", "Asia/Shanghai")

try:
    from PIL import Image
except Exception:  # noqa: BLE001
    print("skip: Pillow 未安装（仅在网关 venv 里跑）")
    raise SystemExit(0)

from engine import ui_learn  # noqa: E402

TMP = Path(tempfile.mkdtemp())
DBF = TMP / "ui-learn-test.db"
OAS = TMP / "oas"
SHOTS = TMP / "shots"
SHOTS.mkdir(parents=True)
ui_learn.DB = DBF

W, H = 1280, 720
BUTTON = (1100, 40, 1160, 100)  # 60x60，右上角关闭按钮


def _reset():
    con = sqlite3.connect(DBF)
    con.executescript(
        "DROP TABLE IF EXISTS events;"
        "CREATE TABLE events (seq INTEGER, acc TEXT, ts TEXT, type TEXT, payload TEXT,"
        " PRIMARY KEY(acc,seq));"
    )
    con.commit()
    con.close()
    (SHOTS / "2026-12-10_18-00-00.png").unlink(missing_ok=True)
    im = Image.new("RGB", (W, H), (20, 24, 32))
    # 画一个“按钮”：白底黑 X，保证裁剪区域不是纯色
    for x in range(1100, 1160):
        for y in range(40, 100):
            im.putpixel((x, y), (240, 240, 240) if (x - y) % 7 else (10, 10, 10))
    im.save(SHOTS / "2026-12-10_18-00-00.png")


def _add_error():
    payload = {
        "seq": 1, "acc": "A", "ts": "2026-12-10T18:00:00+08:00", "type": "error",
        "data": {"code": "UNKNOWN_SCREEN", "hint": "Game page unknown",
                 "screen_dir": str(SHOTS)},
    }
    con = sqlite3.connect(DBF)
    con.execute("INSERT INTO events VALUES (1,'A','2026-12-10T18:00:00+08:00','error',?)",
                (json.dumps(payload),))
    con.commit()
    con.close()


def _fake_model(reply: dict):
    def fake(*args, **kwargs):
        return json.dumps(reply, ensure_ascii=False)
    ui_learn.ai_ops.call_model = fake


def test_learn_ok():
    _reset()
    _add_error()
    _fake_model({
        "found": True,
        "bbox": [BUTTON[0] / W, BUTTON[1] / H, BUTTON[2] / W, BUTTON[3] / H],
        "label": "关闭", "confidence": 0.9, "risk": "safe", "reason": "右上角 X",
    })
    res = ui_learn.learn("A", OAS, api_key="k", model="m", base_url="http://x")
    assert res["ok"], res
    png = Path(res["path"])
    assert png.exists(), png
    im = Image.open(png)
    assert im.size == (60, 60), im.size
    meta = json.loads(png.with_suffix(".json").read_text(encoding="utf-8"))
    assert meta["acc"] == "A" and meta["label"] == "关闭"
    assert meta["bbox"] == [round(v, 4) for v in (1100 / W, 40 / H, 1160 / W, 100 / H)]
    listed = ui_learn.list_learned(OAS)
    assert any(x["template"] == png.name for x in listed)


def test_reject_dangerous_button():
    _reset()
    _add_error()
    _fake_model({
        "found": True,
        "bbox": [0.1, 0.1, 0.2, 0.2],
        "label": "立即购买", "confidence": 0.95, "risk": "safe", "reason": "x",
    })
    res = ui_learn.learn("A", OAS, api_key="k", model="m", base_url="http://x")
    assert not res["ok"] and "危险" in res["error"], res


def test_reject_huge_box():
    _reset()
    _add_error()
    _fake_model({
        "found": True,
        "bbox": [0.0, 0.0, 0.9, 0.9],
        "label": "关闭", "confidence": 0.9, "risk": "safe", "reason": "整屏",
    })
    res = ui_learn.learn("A", OAS, api_key="k", model="m", base_url="http://x")
    assert not res["ok"], res


def test_reject_unsafe():
    _reset()
    _add_error()
    _fake_model({
        "found": True, "bbox": [0.8, 0.05, 0.85, 0.1],
        "label": "关闭", "confidence": 0.9, "risk": "unsafe", "reason": "可能购买",
    })
    res = ui_learn.learn("A", OAS, api_key="k", model="m", base_url="http://x")
    assert not res["ok"] and "不安全" in res["error"], res


if __name__ == "__main__":
    fns = [(k, v) for k, v in sorted(globals().items()) if k.startswith("test_")]
    for name, fn in fns:
        fn()
        print(f"✓ {name}")
    print(f"\n{len(fns)} passed")
