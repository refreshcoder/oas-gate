"""界面文本的兜底翻译：OAS 官方 i18n 查不到时，依次用术语表、AI 缓存，最后才回退原文。

OAS 的 `zh_CN.xml` 覆盖不全（实测 1277 个配置字段里有 511 个仍是英文，
其中 `Delay Date` / `Float Time` 各出现 53 次）。这里补三层：

1. **术语表**（确定性、离线可用）：整句短语表 + 单词组合翻译；
2. **AI 缓存**：`POST /api/i18n/fill` 让模型把剩下的长尾翻一遍，结果落盘
   `gateway/i18n-cache.json`，之后所有请求都走缓存，不再花钱；
3. **原文**：仍然翻不出来就原样返回 —— 宁可显示英文，也不能显示空。

为什么不默认每条都调模型：配置页一次要 400+ 条标签，逐条调用会把额度和延迟打爆；
缓存 + 一次性补全才是可持续的做法。
"""
from __future__ import annotations

import json
import os
import re
import urllib.request
from pathlib import Path

CACHE_PATH = Path(__file__).resolve().parents[1] / "i18n-cache.json"
_AI_MAX_CHARS = 3200          # 单次请求里塞的原文总长度上限
_ai_cfg = {"key": None, "loaded": None}

_cache: dict = {"key": None, "data": {}}
_oas = {"path": None, "loaded": None}

#: 整句短语（大小写不敏感）。这些直译会别扭，必须整句给。
PHRASES = {
    "delay date": "延迟日期",
    "float time": "浮动时间",
    "limit time": "限制时间",
    "green mark name": "绿标名称",
    "green mark type": "绿标类型",
    "run background only": "仅在后台运行",
    "restart when window exists": "窗口已存在时重启",
    "when task queue empty": "任务队列为空时",
    "close game wait duration": "关闭游戏等待时长",
    "close emulator wait duration": "关闭模拟器等待时长",
    "emulator startup lead time": "模拟器提前启动时间",
    "emulator window minimize": "模拟器窗口最小化",
    "reset task datetime enable": "启用任务时间重置",
    "reset task datetime": "任务重置时间",
    "enable courtyard affairs": "启用庭院事务",
    "daily active limit": "每日活跃上限",
    "long rest duration": "长休时长",
    "queue idle threshold": "队列空闲阈值",
    "random delay": "随机延迟",
    "random sleep": "随机休眠",
    "active souls clean": "活跃清理",
    "package name": "包名",
    "control method": "控制方式",
    "screenshot method": "截图方式",
    "emulatorinfo type": "模拟器信息类型",
    "emulatorinfo name": "模拟器信息名",
    "emulatorinfo path": "模拟器信息路径",
    "game path": "游戏路径",
    "profile dir": "配置目录",
    "window pos": "窗口位置",
    "window title": "窗口标题",
    "launch instance": "启动实例",
    "queue mode": "队列模式",
    "sleep start": "睡眠开始",
    "sleep end": "睡眠结束",
    "best demon shinkirou": "最佳蜃气楼",
    "best demon tsuchigumo": "最佳土蜘蛛",
    "best demon gashadokuro": "最佳饿鬼",
    "best demon namazu": "最佳鲶鱼",
    "demon shinkirou": "蜃气楼",
    "demon tsuchigumo": "土蜘蛛",
    "demon gashadokuro": "饿鬼",
    "demon namazu": "鲶鱼",
    "demon oboroguruma": "胧车",
    "demon nightly aramitama": "夜荒魂",
}

#: 单词/缩写（小写）-> 中文。组合翻译靠它。
WORDS = {
    "enable": "启用", "enabled": "启用", "disable": "禁用", "switch": "开关",
    "delay": "延迟", "date": "日期", "float": "浮动", "time": "时间", "times": "次数",
    "green": "绿色", "mark": "标记", "name": "名称", "type": "类型", "class": "等级",
    "user": "用户", "status": "状态", "find": "查找", "mode": "模式", "invite": "邀请",
    "number": "数量", "num": "数量", "count": "次数", "demon": "鬼王", "best": "最佳",
    "boss": "首领", "group": "组", "team": "队伍", "battle": "战斗", "star": "星级",
    "daily": "每日", "limit": "上限", "random": "随机", "sleep": "休眠", "active": "活跃",
    "souls": "御魂", "soul": "御魂", "clean": "清理", "package": "包", "control": "控制",
    "method": "方式", "emulator": "模拟器", "info": "信息", "path": "路径",
    "window": "窗口", "minimize": "最小化", "run": "运行", "background": "后台",
    "only": "仅", "game": "游戏", "profile": "配置", "dir": "目录", "pos": "位置",
    "title": "标题", "launch": "启动", "instance": "实例", "restart": "重启",
    "when": "当", "exists": "存在", "error": "错误", "repeated": "重复", "close": "关闭",
    "wait": "等待", "duration": "时长", "startup": "启动", "lead": "提前", "queue": "队列",
    "idle": "空闲", "threshold": "阈值", "reset": "重置", "task": "任务",
    "datetime": "时间", "affairs": "事务", "courtyard": "庭院", "friend": "好友",
    "invitation": "邀请", "network": "网络", "abnormal": "异常", "costume": "装扮",
    "main": "主", "realm": "境界", "theme": "主题", "shikigami": "式神", "sign": "签名",
    "carpbanner": "鲤鱼旗", "scene": "场景", "broker": "代理", "port": "端口",
    "transport": "传输", "ca": "证书", "username": "用户名", "password": "密码",
    "check": "检查", "true": "真", "ten": "十", "eleven": "十一", "twelve": "十二",
    "thirteen": "十三", "sougenbi": "业原火", "summon": "召唤", "reward": "奖励",
    "floor": "层数", "buy": "购买", "sushi": "寿司", "luck": "幸运", "msg": "消息",
    "hya": "百鬼夜行", "md": "超鬼王", "dokan": "道馆", "preset": "预设",
    "training": "修炼", "cultivation": "培养", "drills": "演练", "ap": "体力",
    "min": "最小", "max": "最大", "interval": "间隔", "attack": "攻击",
    "select": "选择", "share": "分享", "detect": "检测", "auto": "自动",
    "history": "历史", "custom": "自定义", "level": "等级", "list": "列表",
    "force": "强制", "update": "更新", "server": "服务器", "priority": "优先级",
    "success": "成功", "failure": "失败", "next": "下次", "at": "在",
    "enable": "启用", "using": "使用", "use": "使用", "target": "目标",
    "member": "成员", "fast": "快速", "full": "全部", "open": "开启",
    "close": "关闭", "send": "发送", "receive": "接收", "cost": "消耗",
    "energy": "体力", "gold": "金币", "jade": "勾玉", "ticket": "蓝票",
    "schedule": "调度", "rule": "规则", "character": "角色", "usage": "用法",
    "search": "搜索", "cooperation": "协作", "unwanted": "不想要", "names": "名称",
    "greed": "贪吃鬼", "maneki": "招财猫", "kirin": "麒麟", "goryou": "御灵",
    "bondling": "契灵", "shinkirou": "蜃气楼", "tsuchigumo": "土蜘蛛",
    "gashadokuro": "饿鬼", "namazu": "鲶鱼", "oboroguruma": "胧车",
    "utahime": "歌姬", "aramitama": "荒魂", "onmyoji": "阴阳师",
    "iou": "重叠度", "conf": "置信度", "harvest": "收获", "collect": "收取",
    "box": "盒子", "layer": "层", "stone": "石头", "orochi": "八岐大蛇",
}

#: 任务名兜底（OAS i18n 加载不到时也能显示中文）
TASKS = {
    "WantedQuests": "悬赏封印", "DailyTrifles": "每日琐事", "KekkaiUtilize": "结界突破",
    "Delegation": "式神委派", "TalismanPass": "符咒通行", "ExperienceYoukai": "经验妖怪",
    "GoldYoukai": "金币妖怪", "Nian": "年兽", "AreaBoss": "地域鬼王", "RealmRaid": "结界突破",
    "Orochi": "御魂", "Hunt": "狩猎", "DemonEncounter": "逢魔之时", "Restart": "重启",
    "RyouToppa": "御灵", "Exploration": "探索", "Hyakkiyakou": "百鬼夜行",
    "MetaDemon": "超鬼王", "AbyssShadows": "深渊暗影", "GuildBanquet": "寮宴",
    "Duel": "斗技", "EvoZone": "觉醒", "Dokan": "道馆", "SixRealms": "六道之门",
}

_camel = re.compile(r"([a-z0-9])([A-Z])")


def set_oas_i18n(path) -> None:
    """由 main 在拿到 OAS_ROOT 后调用；之后任务名翻译会带上官方译文。"""
    _oas["path"] = str(path) if path else None
    _oas["loaded"] = None


def _oas_tables():
    if _oas["path"] is None:
        return {}, {}
    if _oas["loaded"] is None:
        try:
            from engine.schema import load_i18n
            _oas["loaded"] = load_i18n(_oas["path"])
        except Exception:  # noqa: BLE001 - 官方词典坏了也不能拖垮界面
            _oas["loaded"] = ({}, {})
    return _oas["loaded"]


def _load_cache() -> dict:
    try:
        key = (str(CACHE_PATH), CACHE_PATH.stat().st_mtime)
    except OSError:
        return {}
    if _cache["key"] != key:
        try:
            data = json.loads(CACHE_PATH.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            data = {}
        _cache.update(key=key, data=data if isinstance(data, dict) else {})
    return _cache["data"]


def cache_size() -> int:
    return len(_load_cache())


def remember(mapping: dict) -> int:
    """把新译文并进缓存（原子写），返回累计条数。"""
    data = dict(_load_cache())
    for k, v in (mapping or {}).items():
        if isinstance(k, str) and isinstance(v, str) and k and v:
            data[k] = v
    tmp = CACHE_PATH.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1, sort_keys=True), encoding="utf-8")
    os.replace(tmp, CACHE_PATH)
    _cache.update(key=None)  # 下次 _load_cache 重新读
    return len(data)


def _looks_ascii(s: str) -> bool:
    return bool(s) and all(ord(c) < 128 for c in s)


def _tokens(text: str) -> list[str]:
    spaced = _camel.sub(r"\1 \2", str(text))
    return [t.lower() for t in re.split(r"[^A-Za-z0-9]+", spaced) if t]


def compound(text: str) -> str | None:
    """按单词组合翻译；有一个词不认识就放弃（避免半中半英的怪胎）。"""
    toks = _tokens(text)
    if not toks:
        return None
    out = []
    for t in toks:
        if t.isdigit():
            out.append(t)
            continue
        w = WORDS.get(t)
        if not w:
            return None
        out.append(w)
    return "".join(out)


def translate(text) -> str | None:
    """返回兜底译文；没有把握时返回 None（调用方决定是否回退原文）。"""
    s = str(text or "").strip()
    if not s or not _looks_ascii(s):
        return None  # 本来就是中文/符号，别动
    cache = _load_cache()
    hit = cache.get(s)
    if hit:
        return hit
    low = s.lower()
    phrase = PHRASES.get(low) or PHRASES.get(re.sub(r"[_\-\s]+", " ", low).strip())
    if phrase:
        return phrase
    return compound(s)


def tr(i18n, text) -> str:
    """官方词典 -> 兜底翻译 -> 原文。i18n 是 schema.load_i18n 的 (exact, lower)。"""
    if not text:
        return ""
    s = str(text)
    exact, lower = i18n if isinstance(i18n, tuple) else (i18n or {}, {})
    return exact.get(s) or lower.get(s.lower()) or translate(s) or s


def tr_exact(i18n, text) -> str:
    """只用官方词典（用于枚举值：ADB / scrcpy 这类不能被组合翻译拆碎）。"""
    if not text:
        return ""
    s = str(text)
    exact, lower = i18n if isinstance(i18n, tuple) else (i18n or {}, {})
    return exact.get(s) or lower.get(s.lower()) or s


def tr_text(text) -> str:
    """任务名/日报用：官方词典 -> 任务表 -> AI 缓存 -> 原文。

    这里**不做组合翻译**：任务名是标识符，把 "Next" 拆成「下次」会毁掉语义
    （调度测试里就有一个叫 Next 的任务）。
    """
    if not text:
        return ""
    s = str(text)
    task = TASKS.get(s)
    if task:
        return task
    exact, lower = _oas_tables()
    return exact.get(s) or lower.get(s.lower()) or _load_cache().get(s) or s


def candidate_labels(schema: dict) -> list[str]:
    """收集 schema 里还没翻出来的英文标签（给 AI 补全用）。"""
    out: list[str] = []
    for g in (schema or {}).get("groups", []):
        glabel = g.get("label")
        if isinstance(glabel, str) and _looks_ascii(glabel) and translate(glabel) is None:
            out.append(glabel)
        for it in g.get("items", []):
            for key in ("label", "help"):
                v = it.get(key)
                if isinstance(v, str) and _looks_ascii(v) and translate(v) is None:
                    out.append(v)
    return sorted(set(out))


_TRANSLATE_PROMPT = """你是《阴阳师》自动化脚本 OAS 的界面本地化助手。
把用户给出的英文配置项名称翻译成简洁的中文（2-8 个字，游戏/脚本术语用玩家习惯说法）。
输出一个 JSON 对象：{"原文": "中文"}，不要 markdown、不要解释。
保持专有名词一致：Demon=鬼王、Shikigami=式神、Soul=御魂、Green Mark=绿标、
Emulator=模拟器、Orochi=御魂、Kekkai=结界、Realm Raid=结界突破。
"""


def ai_translate(texts: list[str], cfg: dict, caller=None) -> dict:
    """批量翻译（一次请求 ≤ _AI_MAX_CHARS），返回 {原文: 中文}。caller 可注入以便测试。"""
    texts = [t for t in dict.fromkeys(texts or []) if t]
    if not texts or not cfg.get("api_key"):
        return {}
    caller = caller or _call_model
    out: dict[str, str] = {}
    batch: list[str] = []
    size = 0

    def flush():
        nonlocal batch, size
        if not batch:
            return
        try:
            raw = caller(cfg, _TRANSLATE_PROMPT, "\n".join(batch))
            data = json.loads(raw.strip().strip("`").removeprefix("json").strip())
            if isinstance(data, dict):
                out.update({str(k): str(v) for k, v in data.items() if str(v).strip()})
        except Exception:  # noqa: BLE001 - 翻译失败不影响主流程，下一批继续
            pass
        batch, size = [], 0

    for t in texts:
        if size + len(t) > _AI_MAX_CHARS:
            flush()
        batch.append(t)
        size += len(t) + 1
    flush()
    if out:
        remember(out)
    return out


def _call_model(cfg: dict, system: str, user: str) -> str:
    """最小化实现：直接打 OpenAI 兼容 /chat/completions（与 ai_ops 同协议）。"""
    url = (cfg.get("base_url") or "https://api.deepseek.com").rstrip("/") + "/chat/completions"
    body = json.dumps({
        "model": cfg.get("model") or "deepseek-chat",
        "messages": [{"role": "system", "content": system},
                     {"role": "user", "content": user}],
        "temperature": 0.2,
        "max_tokens": 2000,
    }).encode("utf-8")
    req = urllib.request.Request(url, data=body, method="POST", headers={
        "Content-Type": "application/json",
        "Authorization": f"Bearer {cfg['api_key']}",
    })
    with urllib.request.urlopen(req, timeout=60) as r:
        payload = json.loads(r.read().decode("utf-8", "replace"))
    return payload["choices"][0]["message"]["content"]
