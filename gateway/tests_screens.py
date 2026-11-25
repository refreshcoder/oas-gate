"""截图给 AI：路径映射、挑选、编码、上限。"""
import sys, os, tempfile, base64
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from engine.screens import (resolve_path, pick_images, encode, collect_images,
                            MAX_IMAGES, MAX_IMAGE_BYTES)
from engine.ai_ops import build_user_content, build_prompt

PNG = b'\x89PNG\r\n\x1a\n' + b'\x00' * 64


def _mk(tmp: Path, n: int = 5):
    d = tmp / "log" / "error" / "1794326426183"
    d.mkdir(parents=True)
    for i in range(n):
        (d / f"2026-11-25_10-00-0{i}-000000.png").write_bytes(PNG)
    return d


def test_resolve_container_path():
    with tempfile.TemporaryDirectory() as t:
        root = Path(t)
        d = _mk(root)
        got = resolve_path("/app/OnmyojiAutoScript/log/error/1794326426183", root)
        assert got == d, got


def test_resolve_host_path_passthrough():
    with tempfile.TemporaryDirectory() as t:
        d = _mk(Path(t))
        assert resolve_path(str(d), Path(t)) == d


def test_resolve_missing_returns_none():
    assert resolve_path("/app/OnmyojiAutoScript/log/error/does-not-exist", Path("/tmp")) is None
    assert resolve_path("", Path("/tmp")) is None


def test_resolve_relative():
    with tempfile.TemporaryDirectory() as t:
        root = Path(t)
        d = _mk(root)
        assert resolve_path("log/error/1794326426183", root) == d


def test_pick_images_takes_tail():
    """OAS 存 60 张，应挑最后几张（出错时刻）。"""
    with tempfile.TemporaryDirectory() as t:
        d = _mk(Path(t), 10)
        got = pick_images(d, limit=3)
        assert len(got) == 3
        assert [p.name for p in got] == [p.name for p in sorted(d.glob('*.png'))[-3:]]


def test_pick_images_empty_dir():
    with tempfile.TemporaryDirectory() as t:
        d = Path(t) / "empty"; d.mkdir()
        assert pick_images(d) == []


def test_pick_images_skips_oversized():
    with tempfile.TemporaryDirectory() as t:
        d = Path(t) / "e"; d.mkdir()
        (d / "a.png").write_bytes(PNG)
        (d / "b.png").write_bytes(b'\x00' * (MAX_IMAGE_BYTES + 10))
        got = pick_images(d, limit=5)
        assert [p.name for p in got] == ["a.png"], got


def test_encode_returns_base64():
    with tempfile.TemporaryDirectory() as t:
        p = Path(t) / "x.png"; p.write_bytes(PNG)
        mime, b64 = encode(p)
        assert mime == "image/png" and base64.b64decode(b64) == PNG


def test_collect_images_end_to_end():
    with tempfile.TemporaryDirectory() as t:
        root = Path(t)
        _mk(root, 5)
        out = collect_images("/app/OnmyojiAutoScript/log/error/1794326426183", root)
        assert len(out) == MAX_IMAGES, len(out)
        assert out[0][0] == "image/png"


def test_collect_images_never_raises():
    assert collect_images(None, None) == []
    assert collect_images("/nope", Path("/tmp")) == []
    assert collect_images("garbage", None) == []


# ── 多模态消息格式 ────────────────────────────────────
def test_content_text_only_when_no_images():
    c = build_user_content("hi", None)
    assert isinstance(c, str) and c == "hi"


def test_content_multimodal_shape():
    c = build_user_content("hi", [("image/png", "AAA")])
    assert isinstance(c, list)
    assert c[0] == {"type": "text", "text": "hi"}
    assert c[1]["type"] == "image_url"
    assert c[1]["image_url"]["url"] == "data:image/png;base64,AAA"


def test_prompt_mentions_images():
    p = build_prompt({"code": "X", "image_count": 3, "actions": []})
    assert "截图 3 张" in p
    p2 = build_prompt({"code": "X", "image_count": 0, "actions": []})
    assert "截图" not in p2


if __name__ == "__main__":
    fns = [(k, v) for k, v in sorted(globals().items()) if k.startswith("test_")]
    for name, fn in fns:
        fn(); print(f"✓ {name}")
    print(f"\n{len(fns)} passed")
