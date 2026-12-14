"""AI 托管：判定 + 决策（只产出建议，不直接执行）。

设计约束（用户确认的四条）：

1. **只能从现成动作里选** —— AI 的输出必须是 `error.actions[]` 的子集，
   自创动作一律丢弃。执行层仍然走 `POST /actions/{act}`，与人工点击同一条路径。
2. **OAS 自恢复失败后才触发** —— 同一（账号, 错误码）在窗口内重复 N 次才算
   「自恢复失败」；偶发一次的错不惊动 AI，既省 token 也避免误判。
3. **AI 失败退回人工** —— 超时 / 超额度 / 无法给出合法动作 → NEEDS_HUMAN。
4. **默认只报告不执行** —— `mode=report` 只发建议事件；`mode=auto` 才执行。

安全边界：本模块**不持有**执行能力，只返回 `Decision`。执行由调用方
（main.py）在通过额度与权限检查后自行发起。
"""
from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field

from engine.ai_redact import redact

# ── 额度与超时 ─────────────────────────────────────────────
DEFAULT_DAILY_LIMIT = 20        # 每账号每日最多调用次数
DEFAULT_TIMEOUT = 30.0          # 单次调用超时（秒）
SELF_HEAL_WINDOW = 600.0        # 自恢复判定窗口：10 分钟内
SELF_HEAL_THRESHOLD = 2         # 同码出现 >= 2 次（= 首次重试仍失败）才判为自恢复失败

# 允许 AI 选择的动作：**只取可执行的**，且必须来自该 error 自己的 actions[]
# （不做白名单外的扩展，防止 AI 乱点）
MODE_REPORT = "report"
MODE_AUTO = "auto"


@dataclass
class FailureRecord:
    """同一账号同一错误码的近期出现记录，用于判定「自恢复失败」。"""
    times: list[float] = field(default_factory=list)

    def add(self, now: float):
        self.times.append(now)
        cutoff = now - SELF_HEAL_WINDOW
        self.times = [t for t in self.times if t >= cutoff]

    def count(self) -> int:
        return len(self.times)


@dataclass
class Quota:
    """按账号按天的调用额度。进程内即可，重启清零可接受（更保守）。"""
    daily_limit: int = DEFAULT_DAILY_LIMIT
    _used: dict[str, dict[str, int]] = field(default_factory=dict)

    def _key(self, acc: str, now: float) -> tuple[str, str]:
        # AI 托管是 OASGate 全局能力：不再按账号/配置各算一份额度。
        # 保留 acc 参数是为了兼容调用方，实际落到同一个全局桶。
        return "__global__", time.strftime("%Y-%m-%d", time.localtime(now))

    def remaining(self, acc: str, now: float | None = None) -> int:
        now = now if now is not None else time.time()
        a, d = self._key(acc, now)
        return max(0, self.daily_limit - self._used.get(a, {}).get(d, 0))

    def used(self, acc: str, now: float | None = None) -> int:
        """今天已用掉多少次（面板展示用）。"""
        a, d = self._key(acc, now if now is not None else time.time())
        return self._used.get(a, {}).get(d, 0)

    def set_limit(self, limit: int):
        self.daily_limit = max(1, int(limit))

    def consume(self, acc: str, now: float | None = None) -> bool:
        now = now if now is not None else time.time()
        a, d = self._key(acc, now)
        row = self._used.setdefault(a, {})
        if row.get(d, 0) >= self.daily_limit:
            return False
        row[d] = row.get(d, 0) + 1
        return True


@dataclass
class Decision:
    """AI 的结论。ok=False 时调用方必须退回人工处理。"""
    ok: bool
    action: str | None = None
    reason: str = ""
    confidence: float = 0.0
    raw: str = ""
    error: str = ""
    """模型主动表示：仅凭文本无法判断，需要看截图"""
    need_image: bool = False
    """附加信息：stage=text|vision、images 数量、vision_reason 等"""
    meta: dict = field(default_factory=dict)

    def to_event_data(self) -> dict:
        return {
            "action": self.action,
            "reason": self.reason,
            "confidence": self.confidence,
            "ok": self.ok,
            "error": self.error,
            "need_image": self.need_image,
            **{k: v for k, v in self.meta.items() if k in ("stage", "images", "vision_reason")},
        }


# ── Prompt ─────────────────────────────────────────────────
SYSTEM_PROMPT = """你是游戏自动化脚本（OAS，阴阳师脚本）的运维助手。
脚本在无人值守运行中遇到了无法自行恢复的错误，需要你判断原因并选择一个处置动作。

严格要求：
1. 只能从「可选动作」列表中选择一个，不得自创动作。
2. 如果可选动作都不合适，action 填 null，并在 reason 里说明原因。
3. 输出必须是**单个 JSON 对象**，不要任何额外文字、不要 markdown 代码块。

输出格式：
{"action": "<动作名或 null>", "reason": "<一句话中文说明，说明现象+判断依据>", "confidence": <0到1之间的小数>, "need_image": <true 或 false>}

关于 need_image：默认 false。**只有当仅凭上面的文本信息确实无法判断**
（例如不知道当前卡在哪个界面）时，才置 true 并把 action 填 null，
系统会再提供出错时刻的截图让你重新判断。不要轻易置 true。

动作含义参考：
- adb_restart_game: 用 ADB 重启游戏客户端（游戏/设备侧问题）
- oas_restart: 只重启该账号的 OAS 脚本进程（OAS 自身问题）
- skip: 跳过当前任务
- stop_today: 今天停用
"""


def build_prompt(ctx: dict) -> str:
    """把错误上下文压成一段紧凑的 user 消息。"""
    actions = [a for a in (ctx.get("actions") or []) if a]
    lines = [
        f"错误码：{ctx.get('code')}",
        f"引擎提示：{redact(str(ctx.get('hint') or '（无）'))}",
        f"重复次数：{ctx.get('repeat')} 次（{ctx.get('window_min')} 分钟内）",
        f"当前任务：{ctx.get('task') or '（未知）'}",
        f"当前状态：{ctx.get('state')}",
        f"最近日志（最多 {len(ctx.get('recent_logs') or [])} 条）：",
    ]
    for l in (ctx.get("recent_logs") or []):
        lines.append(f"  - {redact(str(l))}")
    if ctx.get("image_count"):
        lines.append(f"附上出错时刻的截图 {ctx['image_count']} 张（按时间先后），请结合画面判断。")
    g = ctx.get("global_context") or {}
    if g:
        lines.append("OASGate 全局上下文（只读，用于跨账号判断）：")
        for a in (g.get("accounts") or [])[:8]:
            le = a.get("last_error") or {}
            err = f"{le.get('code')}:{le.get('hint','')[:80]}" if le.get("code") else "无"
            lines.append(f"  - {a.get('id')}: state={a.get('state')} task={a.get('task') or '—'} last_error={redact(err)}")
        for e in (g.get("recent_errors") or [])[:8]:
            lines.append(f"  - 近期错误 {e.get('acc')}/{e.get('code')}: {redact(str(e.get('hint') or ''))[:100]}")
    lines.append(f"可选动作：{', '.join(actions) if actions else '（无）'}")
    return "\n".join(lines)


def parse_decision(raw: str, allowed: list[str]) -> Decision:
    """解析模型输出，并**强制校验动作合法性**。

    这是安全关键：模型可能返回列表外的动作、拼错、或者返回一段散文。
    任何不合规都必须降级为「不执行」，而不是猜测。
    """
    if not raw or not raw.strip():
        return Decision(ok=False, error="模型返回空内容")

    text = raw.strip()
    # 容忍 ```json 包裹
    if text.startswith("```"):
        text = text.strip("`")
        if text.lower().startswith("json"):
            text = text[4:]
    # 取第一个 {...}
    start, end = text.find("{"), text.rfind("}")
    if start == -1 or end == -1 or end <= start:
        return Decision(ok=False, error=f"输出不是 JSON：{raw[:120]}")

    try:
        obj = json.loads(text[start:end + 1])
    except Exception as e:  # noqa: BLE001
        return Decision(ok=False, error=f"JSON 解析失败：{e}")

    if not isinstance(obj, dict):
        return Decision(ok=False, error="输出不是对象")

    action = obj.get("action")
    reason = str(obj.get("reason") or "")[:300]
    try:
        conf = float(obj.get("confidence") or 0)
    except Exception:
        conf = 0.0
    conf = max(0.0, min(1.0, conf))

    need_image = bool(obj.get("need_image"))

    if action is None:
        return Decision(ok=False, reason=reason or "模型认为无合适动作",
                        confidence=conf, raw=raw, error="model_declined",
                        need_image=need_image)

    if not isinstance(action, str):
        return Decision(ok=False, reason=reason, confidence=conf, raw=raw,
                        error="action 类型错误")

    if action not in allowed:
        # 模型给了合法格式但不合法/不适用于本错误码的动作
        return Decision(ok=False, reason=reason, confidence=conf, raw=raw,
                        error=f"动作不在允许列表：{action}")

    return Decision(ok=True, action=action, reason=reason, confidence=conf, raw=raw,
                    need_image=need_image)


# ── 调用模型 ───────────────────────────────────────────────
def build_user_content(prompt: str, images: list[tuple[str, str]] | None) -> str | list:
    """构造 user message content。

    有图时用 OpenAI 多模态格式；无图时保持纯字符串（兼容只支持文本的模型）。
    """
    if not images:
        return prompt
    parts: list[dict] = [{"type": "text", "text": prompt}]
    for mime, b64 in images:
        parts.append({
            "type": "image_url",
            "image_url": {"url": f"data:{mime};base64,{b64}"},
        })
    return parts


def call_model(api_key: str, model: str, prompt: str, *,
               images: list[tuple[str, str]] | None = None,
               base_url: str = "https://api.deepseek.com",
               timeout: float = DEFAULT_TIMEOUT,
               system: str | None = None,
               max_tokens: int = 1200) -> str:
    """调用 OpenAI 兼容的 /chat/completions。异常由调用方处理。"""
    url = base_url.rstrip("/") + "/chat/completions"
    body = json.dumps({
        "model": model,
        "messages": [
            {"role": "system", "content": system or SYSTEM_PROMPT},
            {"role": "user", "content": build_user_content(prompt, images)},
        ],
        "temperature": 0.2,
        "max_tokens": max_tokens,
    }).encode("utf-8")
    req = urllib.request.Request(url, data=body, method="POST", headers={
        "Content-Type": "application/json",
        "Authorization": f"Bearer {api_key}",
    })
    with urllib.request.urlopen(req, timeout=timeout) as r:
        payload = json.loads(r.read().decode("utf-8", "replace"))
    return payload["choices"][0]["message"]["content"]


ALLOWED_BY_CODE_DEFAULT = {
    # 兜底：error 事件没带 actions[] 时用契约里的默认集合
    "EMULATOR_UNREACHABLE": ["reconnect", "open_emulator"],
    "GAME_CRASHED": ["restart_game", "restart_emulator"],
    "UNKNOWN_SCREEN": ["skip"],
    "RESOURCE_EMPTY": ["stop_today"],
    "NETWORK": ["retry"],
    "HUMAN_TAKEOVER": ["view_screenshot", "resume", "skip"],
}
