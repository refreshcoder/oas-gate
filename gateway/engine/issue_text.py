"""把错误码翻译成「人话」：现象 + 影响 + 该怎么办。

## 为什么需要

UI-SPEC §4.2 明确禁止处方卡片出现裸的英文/堆栈：

    ✗ ! 需要人工处理
      Request human takeover

    ✓ ! 需要人工处理
      任务连续失败 3 次，引擎已主动停下。
      「继续」从断点重试，「跳过」放弃本次任务。

处方卡片的正文必须回答两个问题：**发生了什么**、**代价是什么**。
`hint` 字段是引擎的原始输出，保留在事件里供日志页查看，但不直接当正文。

## 兜底原则

渲染失败（缺槽位/字段类型不对）时**回退到原 hint**，绝不显示空字符串，
也不抛异常 —— 文案永远不该成为故障源。
"""
from __future__ import annotations

# 每项：模板 + 需要的槽位。槽位缺失时退化为「去掉那半句」的版本。
_TEMPLATES: dict[str, list[tuple[str, tuple[str, ...]]]] = {
    "EMULATOR_UNREACHABLE": [
        ("模拟器连续无响应，{task} 已中断。自动重连 {retry} 次失败，重连成功后从中断点继续。",
         ("task", "retry")),
        ("模拟器连续无响应，{task} 已中断。重连成功后从中断点继续。", ("task",)),
        ("模拟器无法连接。先确认模拟器已启动、ADB 端口没被占用，再点「重连模拟器」。", ()),
    ],
    "GAME_CRASHED": [
        ("游戏闪退，{task} 中断。重启游戏后会回到主界面继续。", ("task",)),
        ("游戏进程异常退出。重启游戏后会回到主界面继续。", ()),
    ],
    "UNKNOWN_SCREEN": [
        ("游戏停在无法识别的界面（常见于客户端更新后的新弹窗）。"
         "建议先看截图确认，再决定跳过还是继续。", ()),
    ],
    "RESOURCE_EMPTY": [
        ("体力或门票已用完，{task} 无法继续。可以今天停用该任务，明天自动恢复。", ("task",)),
        ("体力或门票已用完。可以今天停用该任务，明天自动恢复。", ()),
    ],
    "ACTIVITY_ENDED": [
        ("相关活动已结束，任务不会再执行。建议在配置里关掉它，免得每天空跑。", ()),
    ],
    "NETWORK": [
        ("网络超时，{task} 中断。重试一次通常就能恢复。", ("task",)),
        ("网络超时。重试一次通常就能恢复。", ()),
    ],
    "CONFIG_INVALID": [
        ("配置里有不合法取值，任务无法启动。打开配置页会高亮具体字段。", ()),
    ],
    "HUMAN_TAKEOVER": [
        ("任务 {task} 连续失败 {times} 次，引擎已主动停下。"
         "「继续」从断点重试，「跳过」放弃本次任务。", ("task", "times")),
        ("任务连续失败 {times} 次，引擎已主动停下。"
         "「继续」从断点重试，「跳过」放弃本次任务。", ("times",)),
        ("引擎已主动停下，等待你决定「继续」还是「跳过」。", ()),
    ],
}

# 错误码 → 卡片标题（现象，人话）
TITLES: dict[str, str] = {
    "EMULATOR_UNREACHABLE": "模拟器未响应",
    "GAME_CRASHED": "游戏闪退",
    "UNKNOWN_SCREEN": "卡在不认识的界面",
    "RESOURCE_EMPTY": "体力/门票用完",
    "ACTIVITY_ENDED": "活动已结束",
    "NETWORK": "网络异常",
    "CONFIG_INVALID": "配置不合法",
    "HUMAN_TAKEOVER": "需要人工处理",
}

_FALLBACK_TITLE = "需要处理"


def title(code: str | None) -> str:
    return TITLES.get((code or "").upper(), _FALLBACK_TITLE)


def describe(code: str | None, data: dict | None = None) -> str:
    """生成处方卡片正文。永不抛异常，永不返回空串。"""
    data = data or {}
    c = (code or "").upper()
    variants = _TEMPLATES.get(c)

    if variants:
        for tpl, slots in variants:
            if not all(_has(data, s) for s in slots):
                continue
            try:
                return tpl.format(**{s: data[s] for s in slots})
            except (KeyError, ValueError, IndexError):
                continue

    # 没模板或槽位都不满足：退回 hint。hint 是引擎原文，
    # 可能含英文，但比空字符串强 —— 至少用户知道发生了什么。
    hint = str(data.get("hint") or "").strip()
    if hint:
        return hint
    return "引擎报告了一个问题，详情见日志。"


def _has(data: dict, key: str) -> bool:
    v = data.get(key)
    if v is None or v == "":
        return False
    if key == "times":
        try:
            return int(v) > 0
        except (TypeError, ValueError):
            return False
    return True
