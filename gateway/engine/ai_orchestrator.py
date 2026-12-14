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
from engine import ai_state
from engine.ai_vision import text_is_insufficient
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
                 clock=time.time, persist: bool = False):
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
        self.persist = bool(persist)
        try:
            self.auto_min_confidence = max(0.0, min(1.0, float(
                os.environ.get("AI_AUTO_MIN_CONFIDENCE", "0.80"))))
        except ValueError:
            self.auto_min_confidence = 0.80

    # ---------- 配置 ----------
    @property
    def enabled(self) -> bool:
        return bool(self.api_key) and self.mode in (MODE_REPORT, MODE_AUTO)

    def set_mode(self, mode: str):
        if mode in (MODE_REPORT, MODE_AUTO):
            self.mode = mode

    def apply(self, *, api_key=None, model=None, base_url=None, mode=None, daily_limit=None):
        """面板保存后热更新，不必重启 gateway。"""
        if api_key is not None:
            self.api_key = api_key.strip()
        if model is not None and model.strip():
            self.model = model.strip()
        if base_url is not None and base_url.strip():
            self.base_url = base_url.strip().rstrip("/")
        if mode is not None:
            self.set_mode(mode)
        if daily_limit is not None:
            self.quota.set_limit(daily_limit)

    # ---------- 触发判定 ----------
    def record_failure(self, acc: str, code: str, now: float | None = None) -> int:
        """记录一次错误出现，返回窗口内的累计次数。"""
        now = now if now is not None else self._clock()
        if self.persist:
            return ai_state.record_failure(acc, code, ai_ops.SELF_HEAL_WINDOW, now)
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
        if self.persist:
            n = ai_state.count_failures(acc, code, ai_ops.SELF_HEAL_WINDOW, now)
            last = ai_state.last_trigger(acc, code)
            remaining = max(0, self.quota.daily_limit - ai_state.quota_used(now))
        else:
            with self._lock:
                rec = self._fail.get(key)
                n = rec.count() if rec else 0
                last = self._last_ai.get(key, 0.0)
            remaining = self.quota.remaining(acc, now)
        # 顺序有意为之：额度耗尽是最需要用户知道的状态（要到明天才恢复），
        # 优先报出来，而不是被"冷却中"这种临时原因掩盖。
        if remaining <= 0:
            return False, "当日额度已用尽"
        if n < ai_ops.SELF_HEAL_THRESHOLD:
            return False, f"未达自恢复失败阈值（{n}/{ai_ops.SELF_HEAL_THRESHOLD}）"
        if now - last < AI_COOLDOWN:
            return False, f"冷却中（剩 {int(AI_COOLDOWN - (now - last))} 秒）"
        return True, ""

    def mark_triggered(self, acc: str, code: str, now: float | None = None):
        now = now if now is not None else self._clock()
        if self.persist:
            ai_state.mark_trigger(acc, code, now)
            return
        with self._lock:
            self._last_ai[(acc, code)] = now

    # ---------- 决策 ----------
    def decide(self, ctx: dict, api_key: str | None = None,
               images_provider=None) -> Decision:
        """**两轮决策**：先纯文本，必要时才拉图片。

        `images_provider`: 无参可调用，返回 [(mime, base64)]；只有确定需要看图时
        才会被调用（惰性），从而避免无谓地读盘+编码+发大包。

        返回的 Decision 带 `used_images`，便于前端与账单核对。
        """
        key = api_key or self.api_key
        if not key:
            return Decision(ok=False, error="缺少 API key")

        # ── 第一轮：纯文本 ──
        first = self._call(key, {**ctx, "image_count": 0}, None)
        if first.error.startswith("调用失败"):
            return first

        need, why = text_is_insufficient(ctx, first.need_image)
        if not need or not images_provider:
            first.meta["stage"] = "text"
            first.meta["vision_reason"] = why
            return first

        # ── 第二轮：带图 ──
        try:
            imgs = images_provider() or []
        except Exception:  # noqa: BLE001
            imgs = []
        if not imgs:
            first.meta["stage"] = "text"
            first.meta["vision_reason"] = f"{why}，但没有可用截图"
            return first

        second = self._call(key, {**ctx, "image_count": len(imgs)}, imgs)
        second.meta["stage"] = "vision"
        second.meta["vision_reason"] = why
        second.meta["images"] = len(imgs)
        # 第二轮若失败，退回第一轮的结论而不是直接判失败
        if second.error.startswith("调用失败"):
            first.meta["stage"] = "text"
            first.meta["vision_reason"] = f"{why}，但看图调用失败"
            return first
        return second

    def _call(self, key: str, ctx: dict, images: list[tuple[str, str]] | None) -> Decision:
        """单次模型调用 + 解析。带图失败时降级为纯文本再试一次。"""
        try:
            raw = call_model(key, self.model, build_prompt(ctx), images=images,
                             base_url=self.base_url, timeout=self.timeout)
        except Exception as e:  # noqa: BLE001
            err = f"调用失败：{type(e).__name__}: {str(e)[:120]}"
            if images:
                try:
                    raw = call_model(key, self.model, build_prompt({**ctx, "image_count": 0}),
                                     images=None, base_url=self.base_url, timeout=self.timeout)
                except Exception as e2:  # noqa: BLE001
                    return Decision(ok=False, error=f"{err}（降级纯文本也失败：{e2}）")
            else:
                return Decision(ok=False, error=err)
        d = parse_decision(raw, self.allowed_actions(ctx))
        d.meta = {"stage": "vision" if images else "text", "images": len(images or [])}
        return d

    @staticmethod
    def allowed_actions(ctx: dict) -> list[str]:
        """AI 只选择真实存在的分级修复渠道，不再复写旧动作。

        旧动作 restart_game/restart_emulator 实际只重启 OAS 进程，语义
        和“游戏/模拟器重启”不一致。这里统一暴露：
          game  -> adb_restart_game / oas_restart / skip
          oas   -> oas_restart / skip
          other -> oas_restart / skip
        """
        from engine import error_policy
        domain = error_policy.classify(ctx.get("code"), ctx.get("hint"))
        if domain == "game":
            return ["adb_restart_game", "oas_restart", "skip"]
        if domain in ("oas", "network"):
            return ["oas_restart", "skip"]
        return ["skip"]

    def consume_quota(self, acc: str) -> bool:
        if self.persist:
            return ai_state.consume_quota(self.quota.daily_limit)
        return self.quota.consume(acc)

    def quota_used(self) -> int:
        return ai_state.quota_used() if self.persist else self.quota.used("__global__")

    def record_decision(self, **kw) -> None:
        if self.persist:
            try:
                ai_state.record_decision(**kw)
            except Exception:  # noqa: BLE001 - 观测记录不能影响 AI 主流程
                pass


def build_context(acc: str, acc_name: str, evt_data: dict, repeat: int,
                  state: str, task: str | None, recent_logs: list[str],
                  global_context: dict | None = None) -> dict:
    return {
        "acc": acc,
        "acc_name": acc_name,
        "code": evt_data.get("code"),
        "fingerprint": evt_data.get("fingerprint") or evt_data.get("code"),
        "hint": evt_data.get("hint"),
        "actions": evt_data.get("actions") or [],
        "repeat": repeat,
        "window_min": int(ai_ops.SELF_HEAL_WINDOW // 60),
        "state": state,
        "task": task,
        "recent_logs": recent_logs[-12:],
        # 跨账号上下文：AI 不再只看单个配置/账号，能看到整个 OASGate 的
        # 账号状态、最近错误与全局日志；只读，不获得点击/配置权限。
        "global_context": global_context or {},
    }
