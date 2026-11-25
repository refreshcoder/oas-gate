"""何时该拉出图片（两轮决策）。

用户要求：**默认不带图，只在单凭文本无法处理时才看截图**。

但「无法处理」不能让模型自己说了算——否则它会习惯性地说"我看不清"。
这里用**两条硬判据**，任一成立才进第二轮：

1. **模型明确表示需要看图**
   第一轮 prompt 里要求：如果只靠文本无法判断，把 `need_image` 置 true，
   并且 action 填 null。这是模型主动求助，不是我们猜。

2. **文本信息本身不足以判断**
   即使模型没说要看图，某些情况文本天然不够：
   - 错误码是 `UNKNOWN_SCREEN`（"卡在不认识的界面"——不看画面根本没法判断）
   - 文本里没有任何可用线索（hint 为空且最近日志没有内容）

为什么不做「低置信度就带图」：
低置信度更像是模型在不确定动作选择，而不是缺画面信息；贸然带图会
把成本翻倍却帮不上忙。留作可配置项，默认关闭。

成本取向：**第一轮永远纯文本**；只有上述判据成立，才为同一事件
发起第二轮带图调用。第二轮的额度单独扣，且全局有上限。
"""
from __future__ import annotations

# 文本天然不足的错误码（不看画面无法判断）
IMAGE_REQUIRED_CODES = {
    "UNKNOWN_SCREEN",   # 卡在不认识的界面
}

# 明确表示"必须看画面"的信号
_TEXT_INSUFFICIENT_HINTS = (
    "未知界面", "不认识的界面", "unknown screen",
    "无法识别", "识别失败",
)


def text_is_insufficient(ctx: dict, decision_need_image: bool) -> tuple[bool, str]:
    """判断是否应该进入第二轮（带图）。返回 (是否需要, 原因)。"""
    code = (ctx.get("code") or "").upper()
    hint = (ctx.get("hint") or "")
    logs = ctx.get("recent_logs") or []

    # 判据 1：模型主动要求
    if decision_need_image:
        return True, "模型请求看图"

    # 判据 2a：某些错误码天生需要画面
    if code in IMAGE_REQUIRED_CODES:
        return True, f"错误码 {code} 需要画面判断"

    # 判据 2b：文本线索完全缺失
    if not hint.strip() and not any(str(l).strip() for l in logs):
        return True, "文本无可用线索"

    # 判据 2c：错误信息本身在描述"看不清"
    low = (hint + " ".join(str(l) for l in logs)).lower()
    if any(k in low for k in _TEXT_INSUFFICIENT_HINTS):
        return True, "文本表明发生了识别困难"

    return False, "文本已足够"
