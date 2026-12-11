"""日报 v2：只测纯解析/渲染，不依赖真实 DB。"""
import sys
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, '.')
from engine import report_v2 as V  # noqa: E402

TZ = ZoneInfo("Asia/Shanghai")
DAY = date(2026, 12, 11)
T0 = datetime(2026, 12, 11, 9, 0, tzinfo=TZ)


def _log(minute, task, text):
    return {"dt": T0 + timedelta(minutes=minute), "task": task, "text": text}


def test_number_w():
    assert V._fmt_num(9999) == "+9999"
    assert V._fmt_num(10000) == "+1W"
    assert V._fmt_num(154000000) == "+15400W"
    assert V._fmt_num(-12000) == "-1.2W"
    assert V._fmt_num(None) == "—"


def test_battle_counts_not_double_count_followup():
    logs = [
        _log(1, "RealmRaid", "False battle"),
        _log(1, "RealmRaid", "Battle lost and then refresh"),
        _log(2, "RealmRaid", "Win battle"),
    ]
    c = V._battle_counts(logs, "RealmRaid")
    assert c == {"win": 1, "lose": 1}, c


def test_wanted_and_report_structure():
    logs = [
        _log(1, "WantedQuests", "悬赏目标：击败12个兵通]"),
        _log(2, "KekkaiActivation", "选择挂卡: [勾玉+7/h]"),
        _log(3, "KekkaiUtilize", "确认蹭卡: 太鼓 | 当前值: 50"),
        _log(4, "AreaBoss", "Area boss reputation: 11010"),
        _log(5, "AreaBoss", "Area boss reputation: 11020"),
    ]
    old_stats, old_gains = V.daily_stats, V.daily_gains
    V.daily_stats = lambda *a, **k: {"totals": {"total": 2, "ok": 2, "fail": 0}}
    V.daily_gains = lambda *a, **k: {
        "fields": {"gold": {"delta": 12000}, "jade": {"delta": 50}, "ap": {"delta": 0}}}
    try:
        r = V.build_account("A", DAY, logs=logs)
        text = r["text"]
    finally:
        V.daily_stats, V.daily_gains = old_stats, old_gains
    assert "金币+1.2W" in text
    assert "勾玉+50" in text
    assert "挂卡 1.勾玉+7/09:02" in text
    assert "寄养 1.太鼓/50/09:03" in text
    assert "悬赏封印 1.兵通*12/—/09:01" in text
    assert "地域鬼王 声望11010(+10)" in text
    assert text.startswith("---A---")



def test_report_ocr_fields():
    logs = [
        _log(1, "Hunt", 'REPORT_OCR {"task":"Hunt","texts":["总伤害 25902344"]}'),
        _log(2, "DemonEncounter", 'REPORT_OCR {"task":"DemonEncounter","texts":["评分 S 4000"]}'),
        _log(3, "WantedQuests", 'REPORT_OCR {"task":"WantedQuests","texts":["奖励 30体力"]}'),
        _log(4, "Delegation", 'REPORT_OCR {"task":"Delegation","texts":["奖励 100体力"]}'),
    ]
    old_stats, old_gains = V.daily_stats, V.daily_gains
    V.daily_stats = lambda *a, **k: {"totals": {"total": 0, "ok": 0, "fail": 0}}
    V.daily_gains = lambda *a, **k: {"fields": {}}
    try:
        r = V.build_account("A", DAY, logs=logs)
    finally:
        V.daily_stats, V.daily_gains = old_stats, old_gains
    text = r["text"]
    assert "狩猎战 伤害 25902344" in text
    assert "评分 S 4000" in text
    assert r["ocr"]["hunt_damage"] == 25902344
    assert r["ocr"]["demon_rating"] == "S"


if __name__ == "__main__":
    for fn in [v for k, v in sorted(globals().items()) if k.startswith("test_")]:
        fn()
        print(f"✓ {fn.__name__}")
    print("all report_v2 tests passed")
