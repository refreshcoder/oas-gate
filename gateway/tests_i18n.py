"""界面兜底翻译：术语表 / 组合词 / AI 缓存 / 官方词典优先级。

背景：OAS 的 zh_CN.xml 覆盖不全，实测 1277 个配置字段里 511 个仍是英文
（Delay Date、Float Time 各出现 53 次）。这里锁住兜底链路的行为：
翻得出来要翻对，翻不出来要老老实实返回原文，绝不能出现半中半英或空串。
"""
import json
import os
import sys
import tempfile
from pathlib import Path

TMP = Path(tempfile.mkdtemp())
os.environ["OAS_TZ"] = "Asia/Shanghai"
os.environ["AI_SETTINGS_FILE"] = str(TMP / "ai-settings.json")
os.environ.pop("AI_API_KEY", None)

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from engine import i18n, schema  # noqa: E402

i18n.CACHE_PATH = TMP / "i18n-cache.json"
i18n._cache.update(key=None, data={})


def _reset():
    if i18n.CACHE_PATH.exists():
        i18n.CACHE_PATH.unlink()
    i18n._cache.update(key=None, data={})


def test_phrase_translation():
    _reset()
    assert i18n.translate("Delay Date") == "延迟日期"
    assert i18n.translate("float time") == "浮动时间"
    assert i18n.translate("Run Background Only") == "仅在后台运行"


def test_compound_translation():
    _reset()
    assert i18n.translate("green_mark_type") == "绿标类型"
    assert i18n.translate("screenshot_method") == "截图方式"
    assert i18n.translate("Ten Switch") == "开关10"
    # 英文语序 -> 中文语序
    assert i18n.translate("Best Shinkirou Select") == "选择最佳蜃气楼"
    assert i18n.translate("Best Demon Shinkirou Enable") == "启用最佳鬼王蜃气楼"
    assert i18n.translate("Cooperation Only") == "仅协作"
    assert i18n.translate("Error Repeated") == "重复错误"
    # 连续数字 + group team
    assert i18n.translate("Bondling 2 1 Switch") == "契灵2-1开关"
    assert i18n.translate("Ap Group Team") == "体力队伍"


def test_unknown_stays_untranslated():
    _reset()
    assert i18n.translate("Foo Bar Baz") is None          # 有词不认识 -> 不硬翻
    assert i18n.translate("启用") is None                  # 本来就是中文
    assert i18n.translate("") is None


def test_official_dict_wins_and_falls_back():
    _reset()
    fake = ({"Orochi": "御魂"}, {"orochi": "御魂"})
    assert i18n.tr(fake, "Orochi") == "御魂"               # 官方词典优先
    assert i18n.tr(fake, "Delay Date") == "延迟日期"        # 官方没有 -> 术语表
    assert i18n.tr(fake, "Zzz Unknown") == "Zzz Unknown"   # 都没有 -> 原文
    assert i18n.tr_exact(fake, "ADB") == "ADB"             # 枚举值不拆词


def test_cache_has_priority_over_glossary():
    _reset()
    i18n.remember({"Delay Date": "自定义延迟"})
    assert i18n.translate("Delay Date") == "自定义延迟"
    assert i18n.cache_size() == 1


def test_ai_translate_writes_cache():
    _reset()

    def fake_caller(cfg, system, user):
        return json.dumps({t: f"译_{t.replace(' ', '')}" for t in user.splitlines()}, ensure_ascii=False)

    got = i18n.ai_translate(["Foo Bar", "Biz Baz"], {"api_key": "k"}, caller=fake_caller)
    assert got == {"Foo Bar": "译_FooBar", "Biz Baz": "译_BizBaz"}
    assert i18n.translate("Foo Bar") == "译_FooBar"   # 落盘后可复用
    # 没 key 直接跳过，不报错
    assert i18n.ai_translate(["X Y"], {}) == {}


def test_ai_translate_swallows_bad_model_output():
    _reset()

    def bad(cfg, system, user):
        return "not json at all"

    assert i18n.ai_translate(["A B"], {"api_key": "k"}, caller=bad) == {}


def test_schema_uses_fallback():
    _reset()
    assert schema.tr(({}, {}), "Delay Date") == "延迟日期"
    assert schema.tr(({}, {}), "Package Name") == "包名"
    assert schema.tr_exact(({}, {}), "ADB") == "ADB"
    # 枚举值（ADB/scrcpy）不能因为兜底被拆成中文
    assert schema.tr_exact(({}, {}), "DroidCast_raw") == "DroidCast_raw"


def test_candidate_labels():
    _reset()
    fake_schema = {"groups": [
        {"label": "Script", "items": [
            {"label": "Delay Date"}, {"label": "已翻译"}, {"label": "Foo Bar"},
            {"label": "普通标签"},
        ]},
    ]}
    got = i18n.candidate_labels(fake_schema)
    assert got == ["Foo Bar", "Script"], got


def test_task_names():
    _reset()
    # 内置任务名必须与 OAS 官方词典一致（RyouToppa 曾是「御灵」，实际是寮突破）
    assert i18n.TASKS["RyouToppa"] == "寮突破"
    assert i18n.TASKS["Orochi"] == "八岐大蛇"
    assert i18n.TASKS["KekkaiUtilize"] == "结界蹭卡"
    assert i18n.TASKS["TalismanPass"] == "花合战"
    assert i18n.TASKS["AreaBoss"] == "地域鬼王"
    assert i18n.TASKS["Hunt"] == "狩猎战"
    assert i18n.TASKS["AbyssShadows"] == "狭间暗域"


def test_schedule_projection_has_chinese_label():
    from engine.projection import project_schedule
    from datetime import datetime, timedelta
    now = datetime.now()
    d = {"pending": [{"name": "KekkaiUtilize", "next_run": (now + timedelta(hours=1)).isoformat()},
                     {"name": "AbyssShadows", "next_run": (now + timedelta(hours=2)).isoformat()}]}
    got = project_schedule(d, now=now)
    labels = {x["task"]: x.get("label") for x in got}
    assert labels["KekkaiUtilize"] == "结界蹭卡", labels
    assert labels["AbyssShadows"] == "狭间暗域", labels


def test_official_wins_over_builtin_task():
    _reset()
    old = i18n._oas
    try:
        i18n._oas = {"path": "/fake.xml", "loaded": ({"RyouToppa": "寮突破"}, {"ryoutoppa": "寮突破"})}
        assert i18n.tr_text("RyouToppa") == "寮突破"
        # 官方没有的才退回内置
        assert i18n.tr_text("WantedQuests") == "悬赏封印"
    finally:
        i18n._oas = old
    assert i18n.tr_text("WantedQuests") == "悬赏封印"
    assert i18n.tr_text("Orochi") == "八岐大蛇"
    assert i18n.tr_text("NotATask") == "NotATask"


if __name__ == "__main__":
    fns = [(k, v) for k, v in sorted(globals().items()) if k.startswith("test_")]
    for name, fn in fns:
        fn()
        print(f"✓ {name}")
    print(f"\n{len(fns)} passed")
