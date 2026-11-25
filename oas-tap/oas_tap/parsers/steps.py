"""task.step 聚合。

证据（真实日志 84 文件 / 1590 个任务）：
- step 来源是 `logger.hr(title)` 的 level=3 产物：`<<< TITLE >>>`
  例：`<<< UI GOTO PAGE_MAIN >>>`、`<<< START UTILIZE >>>`、`<<< APP LOGIN >>>`
- 每任务 step 数：median 1 / p90 9 / max 54 —— 量级不大，无需激进降频
- **20.5% 是紧邻重复**（如 `START UTILIZE` 连打 4 次），直接转成事件会刷屏

聚合规则：
1. 连续相同 step 只发一次（去重）；
2. 两次 step 至少间隔 MIN_INTERVAL（契约建议 ≤1 条/2s）；
   被节流掉的 step 不丢弃，而是等下一个窗口一起发（保证最终状态正确）。
3. step 名字转成人类可读（`UI GOTO PAGE_MAIN` → `前往 主界面`）。
"""
from __future__ import annotations

import re
import time

# 原始日志形态（含 rich 标签）
_RAW_HR3 = re.compile(r"\[bold\]<<<\s*(.+?)\s*>>>\[/bold\]|^<<<\s*(.+?)\s*>>>$")

MIN_INTERVAL = 2.0   # 秒，契约 §1.1 验收：task.step ≤ 1 条/2s

# 页面代号 → 中文（取自真实日志出现频次最高的那些）
_PAGE = {
    "PAGE_MAIN": "主界面",
    "PAGE_GUILD": "寮",
    "PAGE_EXPLORATION": "探索",
    "PAGE_TEAM": "队伍",
    "PAGE_HERO_MODE": "式神录",
    "PAGE_SHIKIGAMI": "式神录",
    "PAGE_SUMMON": "召唤",
    "PAGE_SHOP": "商店",
    "PAGE_BATTLE": "战斗",
    "PAGE_REWARD": "结算",
}

# 步骤名 → 中文短语
_VERB = {
    "START UTILIZE": "开始寮任务",
    "START WANTED QUESTS": "开始悬赏封印",
    "HARVEST": "收获",
    "APP LOGIN": "登录游戏",
    "APP RESTART": "重启游戏",
    "DETECT DEVICE": "检测设备",
    "DETECT PACKAGE": "检测游戏包",
}


def humanize(title: str) -> str:
    t = title.strip()
    if t.startswith("UI GOTO "):
        page = t[len("UI GOTO "):].strip()
        return f"前往 {_PAGE.get(page, page.lower())}"
    if t in _VERB:
        return _VERB[t]
    return t.lower() if t.isupper() else t


class StepTracker:
    """有状态聚合器。

    语义：
    - 紧邻重复只计一次；
    - 发出间隔 >= min_interval；
    - 被节流的新 step 会**覆盖**挂起项（保留最新状态），并记入 pending_count，
      由 tick() 在到点时补发，保证「最终状态不丢」。
    """

    def __init__(self, min_interval: float = MIN_INTERVAL, clock=None):
        self.min_interval = min_interval
        self._clock = clock or time.monotonic
        self._last_title: str | None = None
        self._last_emit: float = 0.0
        self._pending: str | None = None
        self._pending_count: int = 0
        self._started: bool = False
        self.task: str | None = None

    def reset(self, task: str | None = None):
        self.task = task
        self._last_title = None
        self._pending = None
        self._pending_count = 0
        self._started = False
        self._last_emit = 0.0

    def _emit_data(self, title: str, count: int = 1) -> dict:
        data = {"step": humanize(title)}
        if count > 1:
            data["collapsed"] = count   # 中间被节流掉的次数，UI 可显示 ×N
        return data

    def feed_raw(self, raw: str) -> dict | None:
        """从**原始**日志文本里认出 `<<< TITLE >>>`（含 rich 标签）再聚合。"""
        m = _RAW_HR3.search((raw or "").strip())
        if not m:
            return None
        return self.feed(m.group(1) or m.group(2))

    def feed(self, title: str) -> dict | None:
        title = (title or "").strip()
        if not title:
            return None
        if title == self._last_title:
            return None            # 紧邻重复吞掉
        now = self._clock()
        # 任务内第一条 step 立即发出，不受节流影响
        if self._started and now - self._last_emit < self.min_interval:
            if self._pending is not None and self._pending != title:
                self._pending_count += 1
            self._pending = title
            self._last_title = title
            return None
        self._last_title = title
        self._pending = None
        self._pending_count = 0
        self._last_emit = now
        self._started = True
        return self._emit_data(title)

    def tick(self, force: bool = False) -> dict | None:
        """周期调用：到点把挂起的 step 发出去。force=True 时无视节流（用于任务结束冲发）。"""
        if self._pending is None:
            return None
        if not force and self._clock() - self._last_emit < self.min_interval:
            return None
        title, count = self._pending, self._pending_count
        self._pending = None
        self._pending_count = 0
        self._last_emit = self._clock()
        return self._emit_data(title, count + 1 if count else 1)
