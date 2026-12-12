"""日报 v2：按账号汇总资源变化与任务明细。

第一层只消费现有 OAS 事件/日志，不改任务代码。拿不到的字段显示「—」，
不猜、不伪造。可用字段见 _parse_* 与 SECTIONS。
"""
from __future__ import annotations

import json
import os
import re
import sqlite3
import urllib.error
import urllib.request
from datetime import date, datetime, timedelta
from pathlib import Path

from engine.history import _parse, _tz, daily_stats
from engine.store import DB
from engine import i18n as _i18n
from engine.report import daily_gains, _events

# 账号日报的固定展示顺序；没有数据的项也保留，显示 —。
SECTIONS = (
    ("foster", "寄养"),
    ("hang", "挂卡"),
    ("duel", "斗技"),
    ("wanted", "悬赏封印"),
    ("delegation", "式神委派"),
    ("realm", "个人突破"),
    ("ryou", "寮突破"),
    ("dokan", "道馆"),
    ("hunt", "狩猎战"),
    ("area", "地域鬼王"),
    ("demon", "逢魔之时"),
    ("youkai", "妖气封印"),
    ("team", "御魂 / 觉醒"),
)

_DAILY_RE = re.compile(r"^(\d{4}-\d{2}-\d{2})$")
_WANTED_RE = re.compile(r"悬赏目标[：:]\s*击败\s*(\d+)\s*个\s*(.+?)\s*$")
_WQ_COUNT_RE = re.compile(r"当前\s*(\d+)\s*/\s*(\d+)")
_DUEL_COUNT_RE = re.compile(r"battle count:\s*(\d+)\s*\|\s*win:\s*(\d+)\s*failure:\s*(\d+)")
_SCORE_RE = re.compile(r"battle score:\s*(\d+)")
_REP_RE = re.compile(r"Area boss reputation:\s*(\d+)")
_DELEGATE_RE = re.compile(r"Enter Delegation:\s*(.+?)\s*$")
_CARD_HANG_RE = re.compile(r"选择挂卡:\s*\[([^\]]+)\]")
_CARD_FOSTER_RE = re.compile(r"确认蹭卡:\s*([^|]+?)\s*\|\s*当前值:\s*(\d+)")
_DOKAN_WIN_RE = re.compile(r"^Win:\s*(True|False)\s*$", re.I)
_DEMON_COUNT_RE = re.compile(r"Demon encounter challenge count:\s*(\d+)\s*/\s*(\d+)")
_HUNT_WIN_RE = re.compile(r"Battle win|Battle result is win|Win battle", re.I)
_HUNT_FAIL_RE = re.compile(r"Battle result is false|False battle|Battle failed", re.I)


def _fmt_time(dt: datetime | None) -> str:
    return dt.strftime("%H:%M") if dt else "—"


def _fmt_num(n: int | None, *, signed: bool = True) -> str:
    if n is None:
        return "—"
    sign = "+" if signed and n > 0 else ""
    if abs(n) >= 10000:
        v = n / 10000
        txt = f"{v:.1f}".rstrip("0").rstrip(".")
        return f"{sign}{txt}W"
    return f"{sign}{n}"


def _logs(acc: str, start: datetime, end: datetime) -> list[dict]:
    """当天该账号的 log 事件；只取一次，供所有解析器复用。"""
    con = sqlite3.connect(DB)
    con.row_factory = sqlite3.Row
    rows = con.execute(
        "SELECT ts,payload FROM events WHERE acc=? AND type='log' AND ts>=? AND ts<? ORDER BY ts",
        (acc, start.isoformat(), end.isoformat()),
    ).fetchall()
    con.close()
    out = []
    for r in rows:
        try:
            evt = json.loads(r["payload"])
        except Exception:  # noqa: BLE001
            continue
        dt = _parse(r["ts"])
        if dt is None:
            continue
        d = evt.get("data") or {}
        out.append({"dt": dt, "task": str(d.get("task") or ""), "text": str(d.get("text") or "")})
    return out


def _is_report_log(text: str) -> bool:
    head = (text or "").lstrip()[:40]
    return "REPORT_OCR" in head or "REPORT_METRIC" in head


def _by_task(logs: list[dict], task: str) -> list[dict]:
    """普通日志视图：排除 REPORT_OCR/REPORT_METRIC，避免 JSON 文本被当任务日志。"""
    return [x for x in logs if x["task"] == task and not _is_report_log(x["text"])]


def _unique(items: list[dict], key) -> list[dict]:
    seen = set()
    out = []
    for x in items:
        k = key(x)
        if k in seen:
            continue
        seen.add(k)
        out.append(x)
    return out


def _ocr_texts(logs: list[dict], task: str) -> list[str]:
    out = []
    for x in logs:
        if x["task"] != task:
            continue
        text = x["text"]
        if not text.startswith("REPORT_OCR "):
            continue
        try:
            payload = json.loads(text[len("REPORT_OCR "):])
        except Exception:  # noqa: BLE001
            continue
        for t in payload.get("texts") or []:
            t = str(t).strip()
            if t:
                out.append(t)
    return out


def _pick_damage(texts: list[str]) -> int | None:
    best = None
    for t in texts:
        m = re.search(r"(?:总伤害|伤害)[^\d]{0,12}([\d,]{3,})", t)
        if not m:
            continue
        try:
            n = int(m.group(1).replace(",", ""))
        except ValueError:
            continue
        if n > 0 and (best is None or n > best):
            best = n
    return best


def _pick_rating(texts: list[str]) -> tuple[str, int | None] | None:
    for i, t in enumerate(texts):
        if "评分" not in t and "评价" not in t:
            continue
        joined = " ".join(texts[i:i + 3])
        m = re.search(r"([SABCD])(?:\s|$)", joined)
        n = re.search(r"(\d{2,})", joined)
        if m or n:
            return (m.group(1) if m else "—", int(n.group(1)) if n else None)
    return None


def _pick_reward(texts: list[str]) -> str:
    for t in texts:
        if re.search(r"奖励|获得", t) and re.search(r"\d", t):
            return re.sub(r"\s+", " ", t).strip()
    for t in texts:
        if re.search(r"勾玉|体力|金币|蓝票|厕纸|荣誉|勋章", t) and re.search(r"\d", t):
            return re.sub(r"\s+", " ", t).strip()
    return ""


def _parse_hang(logs: list[dict]) -> list[dict]:
    items = []
    for x in _by_task(logs, "KekkaiActivation"):
        m = _CARD_HANG_RE.search(x["text"])
        if m:
            items.append({"card": m.group(1), "time": _fmt_time(x["dt"])})
    return _unique(items, lambda x: x["card"])


def _parse_foster(logs: list[dict]) -> list[dict]:
    items = []
    for x in _by_task(logs, "KekkaiUtilize"):
        m = _CARD_FOSTER_RE.search(x["text"])
        if m:
            items.append({"type": m.group(1).strip(), "value": int(m.group(2)),
                          "friend": "", "time": _fmt_time(x["dt"])})
    return _unique(items, lambda x: (x["type"], x["value"]))


def _parse_duel(logs: list[dict]) -> dict | None:
    xs = _by_task(logs, "Duel")
    if not xs:
        return None
    win = lose = 0
    scores: list[int] = []
    for x in xs:
        m = _DUEL_COUNT_RE.search(x["text"])
        if m:
            win, lose = int(m.group(2)), int(m.group(3))
        m = _SCORE_RE.search(x["text"])
        if m:
            scores.append(int(m.group(1)))
    if not win and not lose and not scores:
        return None
    delta = (scores[-1] - scores[0]) if len(scores) >= 2 else (0 if scores else None)
    return {"win": win, "lose": lose, "score_delta": delta}


def _parse_wanted(logs: list[dict]) -> list[dict]:
    items = []
    for x in _by_task(logs, "WantedQuests"):
        m = _WANTED_RE.search(x["text"])
        if not m:
            continue
        monster = m.group(2).strip()
        monster = re.sub(r"[\[\]（）()【】].*$", "", monster).strip()
        items.append({"monster": monster, "need": int(m.group(1)),
                      "reward": "", "friend": "", "time": _fmt_time(x["dt"])})
    return _unique(items, lambda x: (x["monster"], x["need"]))


def _parse_delegation(logs: list[dict]) -> list[dict]:
    items = []
    for x in _by_task(logs, "Delegation"):
        m = _DELEGATE_RE.search(x["text"])
        if m:
            items.append({"name": m.group(1).strip(), "reward": "", "time": _fmt_time(x["dt"])})
    return _unique(items, lambda x: x["name"])


def _battle_counts(logs: list[dict], task: str) -> dict | None:
    xs = _by_task(logs, task)
    if not xs:
        return None
    # 只数真正的“战斗结束”行，避免把 Battle lost and then refresh
    # 这类后续处理重复算成一次失败。
    win = sum(1 for x in xs if re.match(r"^(Win battle|Battle result is win|Battle win)$", x["text"].strip(), re.I))
    lose = sum(1 for x in xs if re.match(r"^(False battle|Battle result is false)$", x["text"].strip(), re.I))
    if not win and not lose:
        return None
    return {"win": win, "lose": lose}


def _parse_dokan(logs: list[dict]) -> dict | None:
    xs = _by_task(logs, "Dokan")
    if not xs:
        return None
    win = sum(1 for x in xs if re.match(r"Win:\s*True", x["text"], re.I))
    lose = sum(1 for x in xs if re.match(r"Win:\s*False", x["text"], re.I))
    if not win and not lose:
        return None
    return {"win": win, "lose": lose}


def _parse_area(logs: list[dict]) -> dict | None:
    vals = []
    for x in _by_task(logs, "AreaBoss"):
        m = _REP_RE.search(x["text"])
        if m:
            vals.append(int(m.group(1)))
    if not vals:
        return None
    return {"before": vals[0], "after": vals[-1], "delta": vals[-1] - vals[0]}


def _parse_demon(logs: list[dict]) -> dict | None:
    for x in _by_task(logs, "DemonEncounter"):
        m = _DEMON_COUNT_RE.search(x["text"])
        if m:
            return {"count": f"{m.group(1)}/{m.group(2)}", "rating": "—", "score": "—"}
    return None


def _parse_youkai(logs: list[dict]) -> dict[str, dict]:
    names = {"ExperienceYoukai": "经验妖怪", "GoldYoukai": "金币妖怪",
             "Nian": "年兽", "Tako": "石距"}
    out = {}
    for task, label in names.items():
        c = _battle_counts(logs, task) or {"win": 0, "lose": 0}
        out[task] = {"label": label, **c, "attempt": c["win"] + c["lose"]}
    return out


def _parse_team(logs: list[dict]) -> list[dict]:
    """御魂/觉醒：只做现有 OCR 能支撑的近似，不强行编好友×次数。"""
    out = []
    for task, label in (("Orochi", "御魂"), ("EvoZone", "觉醒")):
        xs = _by_task(logs, task)
        if not xs:
            continue
        wins = sum(1 for x in xs if re.match(r"^(Win battle|Battle win)$", x["text"].strip(), re.I))
        friends = []
        for x in xs:
            if "FRIEND_NAME_" in x["text"]:
                m = re.search(r"\[(.*?)\]", x["text"])
                if m:
                    for n in re.findall(r"'([^']+)'", m.group(1)):
                        if n not in friends and not n.startswith("OCR"):
                            friends.append(n)
        if wins or friends:
            out.append({"label": label, "wins": wins, "friends": friends[:5]})
    return out


def _render_account(r: dict) -> str:
    lines = [f"---{r['id']}---", r["resource_line"]]
    for key, label in SECTIONS:
        sec = r["sections"].get(key)
        if not sec:
            lines.append(f"{label} —")
            continue
        lines.append(f"{label} {sec}")
    return "\n".join(lines)


def build_account(acc: str, day: date, logs: list[dict] | None = None) -> dict:
    start = datetime.combine(day, datetime.min.time(), tzinfo=_tz())
    end = start + timedelta(days=1)
    logs = logs if logs is not None else _logs(acc, start, end)
    st = daily_stats(acc, days=1, now=end - timedelta(seconds=1))
    totals = st.get("totals") or {}
    gain = daily_gains(acc, start, end).get("fields") or {}
    parts = []
    for key, label in (("gold", "金币"), ("jade", "勾玉"), ("ap", "体力")):
        f = gain.get(key)
        parts.append(f"{label}{_fmt_num(f['delta']) if f else '—'}")
    sections: dict[str, str] = {}
    hang = _parse_hang(logs)
    if hang:
        sections["hang"] = " ".join(
            f"{i + 1}.{x['card'].replace('/h', '')}/{x['time']}" for i, x in enumerate(hang[:10]))
    foster = _parse_foster(logs)
    if foster:
        sections["foster"] = " ".join(
            f"{i + 1}.{x['type']}/{x['value']}/{x['time']}" for i, x in enumerate(foster[:10]))
    duel = _parse_duel(logs)
    if duel:
        score = "—" if duel["score_delta"] is None else f"{duel['score_delta']:+d}"
        sections["duel"] = f"胜 {duel['win']} 负 {duel['lose']} 积分 {score}"
    wanted = _parse_wanted(logs)
    if wanted:
        sections["wanted"] = " ".join(
            f"{i + 1}.{x['monster']}*{x['need']}/{x['reward'] or '—'}/{x['time']}"
            for i, x in enumerate(wanted[:10]))
    delegation = _parse_delegation(logs)
    if delegation:
        sections["delegation"] = " ".join(
            f"{i + 1}.{x['name']}/{x['reward'] or '—'}/{x['time']}"
            for i, x in enumerate(delegation[:10]))
    for key, task in (("realm", "RealmRaid"), ("ryou", "RyouToppa")):
        c = _battle_counts(logs, task)
        if c:
            sections[key] = f"胜 {c['win']} 负 {c['lose']}"
    dokan = _parse_dokan(logs)
    if dokan:
        sections["dokan"] = f"胜 {dokan['win']} 负 {dokan['lose']}"
    hunt = _battle_counts(logs, "Hunt")
    if hunt:
        sections["hunt"] = f"伤害 —（胜负记录：{hunt['win']}）"
    area = _parse_area(logs)
    if area:
        sections["area"] = f"声望{area['before']}({area['delta']:+d})"
    demon = _parse_demon(logs)
    if demon:
        sections["demon"] = f"评分 {demon['rating']} {demon['score']}（挑战 {demon['count']}）"
    youkai = _parse_youkai(logs)
    if youkai:
        sections["youkai"] = " ".join(
            f"{v['label']}{v['win']}/{v['attempt']}" for v in youkai.values())
    team = _parse_team(logs)
    if team:
        sections["team"] = " ".join(
            f"{x['label']} {'/'.join(x['friends']) or '—'} × {x['wins']}" for x in team)

    # 第二层本地补丁的原始 OCR。字段拿不到时保持第一层的 —。
    ocr = {}
    hunt_texts = _ocr_texts(logs, "Hunt")
    if hunt_texts:
        dmg = _pick_damage(hunt_texts)
        if dmg is not None:
            ocr["hunt_damage"] = dmg
            sections["hunt"] = f"伤害 {dmg}"
    demon_texts = _ocr_texts(logs, "DemonEncounter")
    if demon_texts:
        rt = _pick_rating(demon_texts)
        if rt:
            grade, score = rt
            ocr["demon_rating"], ocr["demon_score"] = grade, score
            count = _parse_demon(logs) or {}
            sections["demon"] = f"评分 {grade} {score if score is not None else '—'}" + (
                f"（挑战 {count.get('count')}）" if count.get("count") else "")
    wanted_reward = _pick_reward(_ocr_texts(logs, "WantedQuests"))
    if wanted_reward and wanted:
        ocr["wanted_reward"] = wanted_reward
        sections["wanted"] = sections.get("wanted", "") + f" 奖励: {wanted_reward}"
    delegation_reward = _pick_reward(_ocr_texts(logs, "Delegation"))
    if delegation_reward and delegation:
        ocr["delegation_reward"] = delegation_reward
        sections["delegation"] = sections.get("delegation", "") + f" 奖励: {delegation_reward}"
    r = {
        "id": acc,
        "date": day.isoformat(),
        "summary": {
            "total": totals.get("total", 0), "ok": totals.get("ok", 0),
            "fail": totals.get("fail", 0),
        },
        "resources": {k: (gain[k]["delta"] if k in gain else None) for k in ("gold", "jade", "ap")},
        "resource_line": " ".join(parts),
        "sections": sections,
        "ocr": ocr,
    }
    r["text"] = _render_account(r)
    return r


def build(day: date, accounts: list[str]) -> dict:
    reports = [build_account(a, day) for a in accounts if a and a != "normal"]
    total = sum(r["summary"]["total"] for r in reports)
    ok = sum(r["summary"]["ok"] for r in reports)
    fail = sum(r["summary"]["fail"] for r in reports)
    lines = [f"{day.isoformat()} - 共 {total} 次任务，成功 {ok}，失败 {fail}"]
    for r in reports:
        lines.append(r["text"])
    return {"date": day.isoformat(), "accounts": reports, "text": "\n".join(lines).rstrip()}


def render(report: dict) -> str:
    return report.get("text", "")


def find_sc3key(accounts: list[str]) -> str:
    """从 OAS 配置的 Script.error.notify_config 里找 Server 酱 3 的 key。"""
    env = (os.environ.get("OAS_REPORT_SC3KEY") or "").strip()
    if env:
        return env
    root = Path(os.environ.get("OAS_ROOT") or "/app/OnmyojiAutoScript")
    for acc in accounts:
        try:
            data = json.loads((root / "config" / f"{acc}.json").read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            continue
        raw = ((data.get("script") or {}).get("error") or {}).get("notify_config")
        text = raw if isinstance(raw, str) else json.dumps(raw or {}, ensure_ascii=False)
        m = re.search(r"sc3key:\s*([0-9A-Za-z]+)", text)
        if m:
            return m.group(1)
    return ""


def push_serverchan3(key: str, title: str, desp: str) -> tuple[bool, str]:
    if not key:
        return False, "no sc3key"
    url = f"https://{key}.push.ft07.com/send"
    body = json.dumps({"title": title, "desp": desp, "tags": "OAS|日报"},
                      ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(url, data=body, headers={
        "Content-Type": "application/json;charset=utf-8",
        "User-Agent": "Mozilla/5.0 (unraid) oas-gate-report",
    })
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            text = resp.read()[:300].decode("utf-8", "replace")
            return resp.status == 200 and '"code":0' in text.replace(" ", ""), text
    except urllib.error.HTTPError as e:
        return False, f"HTTP {e.code} {e.read()[:200]}"
    except Exception as e:  # noqa: BLE001
        return False, f"{type(e).__name__}: {e}"


def push_day(day: date, accounts: list[str], out_dir: str | None = None) -> dict:
    rep = build(day, accounts)
    key = find_sc3key(accounts)
    if not key:
        return {"ok": False, "error": "没有找到 Server 酱 sc3key", **rep}
    ok, detail = push_serverchan3(key, f"OAS 日报 {day.isoformat()}", rep["text"])
    if ok:
        root = Path(out_dir or os.environ.get("OAS_REPORTS_DIR") or "/data/reports")
        root.mkdir(parents=True, exist_ok=True)
        (root / f"{day.isoformat()}.pushed").write_text(
            datetime.now(_tz()).isoformat(), encoding="utf-8")
    return {"ok": ok, "detail": detail, "key_tail": key[-4:], **rep}


def schedule_loop(accounts_fn, out_dir: str | None = None):
    """每天 00:05（OAS_TZ）生成前一天日报；由 main.startup 启动。"""
    import asyncio

    root = Path(out_dir or os.environ.get("OAS_REPORTS_DIR") or "/data/reports")

    def save(day: date, push: bool = True) -> None:
        accounts = list(accounts_fn())
        rep = build(day, accounts)
        root.mkdir(parents=True, exist_ok=True)
        (root / f"{day.isoformat()}.json").write_text(
            json.dumps(rep, ensure_ascii=False, indent=2), encoding="utf-8")
        (root / f"{day.isoformat()}.md").write_text(rep["text"], encoding="utf-8")
        print(f"[report] {day} saved ({len(rep['accounts'])} accounts)", flush=True)
        if not push:
            return
        marker = root / f"{day.isoformat()}.pushed"
        if marker.exists():
            print(f"[report] {day} already pushed", flush=True)
            return
        key = find_sc3key(accounts)
        if not key:
            print("[report] no sc3key; skip push", flush=True)
            return
        ok, detail = push_serverchan3(key, f"OAS 日报 {day.isoformat()}", rep["text"])
        if ok:
            marker.write_text(datetime.now(_tz()).isoformat(), encoding="utf-8")
            print(f"[report] {day} pushed (...{key[-4:]})", flush=True)
        else:
            print(f"[report] push failed: {detail}", flush=True)

    async def run_forever():
        # 启动补跑：服务如果在 00:05 之后才启动，补生成昨天的日报。
        now = datetime.now(_tz())
        if (now.hour, now.minute) >= (0, 5):
            yesterday = (now.date() - timedelta(days=1))
            target = root / f"{yesterday.isoformat()}.json"
            marker = root / f"{yesterday.isoformat()}.pushed"
            if not target.exists() or not marker.exists():
                try:
                    await asyncio.to_thread(save, yesterday)
                except Exception as e:  # noqa: BLE001
                    print(f"[report] catch-up failed: {type(e).__name__}: {e}", flush=True)
        while True:
            now = datetime.now(_tz())
            nxt = now.replace(hour=0, minute=5, second=0, microsecond=0)
            if nxt <= now:
                nxt += timedelta(days=1)
            await asyncio.sleep(max(1.0, (nxt - now).total_seconds()))
            try:
                await asyncio.to_thread(save, (nxt - timedelta(days=1)).date())
            except Exception as e:  # noqa: BLE001
                print(f"[report] failed: {type(e).__name__}: {e}", flush=True)

    return run_forever()
