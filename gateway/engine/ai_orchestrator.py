"""AI 托管的编排：触发判定 -> 调模型 -> 决定是否执行。

与 `ai_ops`（纯逻辑）分开，这里负责**状态与副作用**，便于单测触发条件。

触发条件（严格）：
  - 托管开关打开（report/auto）
  - 同一账号 + 同一错误码，在窗口内出现 >= SELF_HEAL_THRESHOLD 次
    （即 OAS 已经自己试过一次、仍失败）
  - 该账号当日额度未用尽
  - 同一错误码有冷却（防止一次故障刷爆额度）

不满足时**什么都不做**，让原有的 NEEDS_HUMAN 流程照常进行。
"""
from __future__ import annotations

import os
import threading
import time

from engine import ai_ops
from engine.ai_ops import (
    Decision, FailureRecord, Quota, build_prompt, call_model, parse_decision,
    ALLOWED_BY_CODE_DEFAULT, MODE_AUTO, MODE_REPORT,
)

# 同一账号同一错误码的 AI 调用冷却（秒）：避免一次持续故障反复花钱
AI_COOLDOWN = 300.0


class AiOps:
    def __init__(self, api_key: str | None = None, model: str | None = None,
                 mode: str = MODE_REPORT, daily_limit: int = ai_ops.DEFAULT_DAILY_LIMIT,
                 base_url: str | None = None, timeout: float = ai_ops.DEFAULT_TIMEOUT,
                 clock=time.time):
        self.api_key = api_key or os.environ.get("AI_API_KEY", "")
        self.model = model or os.environ.get("AI_MODEL", "deepseek-chat")
        self.base_url = base_url or os.environ.get("AI_BASE_URL", "https://api.deepseek.com")
        self.timeout = timeout
        self.mode = mode if mode in (MODE_REPORT, MODE_AUTO) else MODE_REPORT
        self.quota = Quota(daily_limit=daily_limit)
        self._fail: dict[tuple[str, str], FailureRecord] = {}
        self._last_ai: dict[tuple[str, str], float] = {}
        self._lock = threading.Lock()
        self._clock = clock

    # ---------- 配置 ----------
    @property
    def enabled(self) -> bool:
        return bool(self.api_key) and self.mode in (MODE_REPORT, MODE_AUTO)

    def set_mode(self, mode: str):
        if mode in (MODE_REPORT, MODE_AUTO):
            self.mode = mode

    # ---------- 触发判定 ----------
    def record_failure(self, acc: str, code: str, now: float | None = None) -> int:
        """记录一次错误出现，返回窗口内的累计次数。"""
        now = now if now is not None else self._clock()
        with self._lock:
            key = (acc, code)
            rec = self._fail.setdefault(key, FailureRecord())
            rec.add(now)
            return rec.count()

    def should_trigger(self, acc: str, code: str, now: float | None = None) -> tuple[bool, str]:
        """返回 (是否触发, 不触发的理由)。理由用于日志/事件，便于排查。"""
        now = now if now is not None else self._clock()
        if not self.enabled:
            return False, "未启用（缺 API key 或 mode）"
        key = (acc, code)
        with self._lock:
            rec = self._fail.get(key)
            n = rec.count() if rec else 0
            last = self._last_ai.get(key, 0.0)
        # 顺序有意为之：额度耗尽是最需要用户知道的状态（要到明天才恢复），
        # 优先报出来，而不是被"冷却中"这种临时原因掩盖。
        if self.quota.remaining(acc, now) <= 0:
            return False, "当日额度已用尽"
        if n < ai_ops.SELF_HEAL_THRESHOLD:
            return False, f"未达自恢复失败阈值（{n}/{ai_ops.SELF_HEAL_THRESHOLD}）"
        if now - last < AI_COOLDOWN:
            return False, f"冷却中（剩 {int(AI_COOLDOWN - (now - last))} 秒）"
        return True, ""

    def mark_triggered(self, acc: str, code: str, now: float | None = None):
        now = now if now is not None else self._clock()
        with self._lock:
            self._last_ai[(acc, code)] = now

    # ---------- 决策 ----------
    def decide(self, ctx: dict, api_key: str | None = None,
               images: list[tuple[str, str]] | None = None,
               allow_images: bool = True) -> Decision:
        """同步调用模型并解析。**不执行任何动作**。

        图片是可选增强：`allow_images=False` 或没有图时退回纯文本，
        保证在只支持文本的模型/端点上仍然可用。
        """
        key = api_key or self.api_key
        if not key:
            return Decision(ok=False, error="缺少 API key")

        use_images = images if (allow_images and images) else None
        if images and not allow_images:
            ctx = {**ctx, "image_count": 0}
        elif use_images:
            ctx = {**ctx, "image_count": len(use_images)}

        try:
            raw = call_model(key, self.model, build_prompt(ctx),
                             images=use_images,
                             base_url=self.base_url, timeout=self.timeout)
        except Exception as e:  # noqa: BLE001
            err = f"调用失败：{type(e).__name__}: {str(e)[:120]}"
            # 带图失败（模型不支持视觉）时降级为纯文本重试一次
            if use_images:
                try:
                    raw = call_model(key, self.model, build_prompt({**ctx, "image_count": 0}),
                                     images=None, base_url=self.base_url, timeout=self.timeout)
                except Exception as e2:  # noqa: BLE001
                    return Decision(ok=False, error=f"{err}（降级纯文本也失败：{e2}）")
            else:
                return Decision(ok=False, error=err)
        return parse_decision(raw, self.allowed_actions(ctx))

    @staticmethod
    def allowed_actions(ctx: dict) -> list[str]:
        """AI 可选动作 = 该 error 自带的 actions[] ∩ 可执行动作。

        `ctx['actions']` 为空时退回契约默认集合。
        """
        from engine.actions import PROCESS_ACTIONS
        raw = [a for a in (ctx.get("actions") or []) if isinstance(a, str)]
        if not raw:
            raw = ALLOWED_BY_CODE_DEFAULT.get(ctx.get("code") or "", [])
        return [a for a in raw if a in PROCESS_ACTIONS]

    def consume_quota(self, acc: str) -> bool:
        return self.quota.consume(acc)


def build_context(acc: str, acc_name: str, evt_data: dict, repeat: int,
                  state: str, task: str | None, recent_logs: list[str]) -> dict:
    return {
        "acc": acc,
        "acc_name": acc_name,
        "code": evt_data.get("code"),
        "hint": evt_data.get("hint"),
        "actions": evt_data.get("actions") or [],
        "repeat": repeat,
        "window_min": int(ai_ops.SELF_HEAL_WINDOW // 60),
        "state": state,
        "task": task,
        "recent_logs": recent_logs[-12:],
    }
