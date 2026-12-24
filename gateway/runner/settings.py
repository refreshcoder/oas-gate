"""Runner defaults and environment switches.

Safety defaults matter more than convenience:
- Runner is off unless explicitly enabled.
- Action execution is disabled in Phase 0/1.
- Screenshot/observe timing is conservative.
"""
from __future__ import annotations

import os


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, str(default)))
    except ValueError:
        return default


def _env_float(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name, str(default)))
    except ValueError:
        return default


RUNNER_ENABLED = os.environ.get("RUNNER_ENABLED", "0") == "1"
# Phase 0/1 is observe-only. This flag is intentionally not read from a UI
# request; enabling actions is a separate reviewed change.
ACTIONS_ENABLED = os.environ.get("RUNNER_ACTIONS_ENABLED", "0") == "1"

OAS_ROOT = os.environ.get("OAS_ROOT") or "/app/OnmyojiAutoScript"
ASSET_ROOT = os.environ.get("RUNNER_ASSET_ROOT") or os.path.join(
    os.path.dirname(__file__), "assets")

OBSERVE_MIN_S = _env_float("RUNNER_OBSERVE_MIN_S", 8.0)
OBSERVE_MAX_S = _env_float("RUNNER_OBSERVE_MAX_S", 15.0)
VERIFY_MIN_S = _env_float("RUNNER_VERIFY_MIN_S", 0.8)
VERIFY_MAX_S = _env_float("RUNNER_VERIFY_MAX_S", 1.5)
VERIFY_RETRY_MAX = _env_int("RUNNER_VERIFY_RETRY_MAX", 0)
ACTION_DELAY_MIN_S = _env_float("RUNNER_ACTION_DELAY_MIN_S", 1.0)
ACTION_DELAY_MAX_S = _env_float("RUNNER_ACTION_DELAY_MAX_S", 2.5)
APPROVAL_TTL_S = _env_int("RUNNER_APPROVAL_TTL_S", 300)
SHOT_RETENTION_DAYS = _env_int("RUNNER_SHOT_RETENTION_DAYS", 7)
EVENT_RETENTION_DAYS = _env_int("RUNNER_EVENT_RETENTION_DAYS", 30)
ACTION_RETENTION_DAYS = _env_int("RUNNER_ACTION_RETENTION_DAYS", 30)
RUN_RETENTION_DAYS = _env_int("RUNNER_RUN_RETENTION_DAYS", 30)
RETENTION_INTERVAL_S = _env_float("RUNNER_RETENTION_INTERVAL_S", 3600.0)

SCREENSHOT_TIMEOUT_S = _env_float("RUNNER_SCREENSHOT_TIMEOUT_S", 5.0)
ACTION_TIMEOUT_S = _env_float("RUNNER_ACTION_TIMEOUT_S", 5.0)
HEARTBEAT_STALE_S = _env_float("RUNNER_HEARTBEAT_STALE_S", 15.0)

MAX_ACTIONS_PER_MIN = _env_int("RUNNER_MAX_ACTIONS_PER_MIN", 8)
MIN_ACTION_INTERVAL_S = _env_float("RUNNER_MIN_ACTION_INTERVAL_S", 0.8)
SAME_TARGET_COOLDOWN_S = _env_float("RUNNER_SAME_TARGET_COOLDOWN_S", 8.0)
SESSION_MAX_MINUTES = _env_int("RUNNER_SESSION_MAX_MINUTES", 50)
DAILY_ACTIVE_MAX_MINUTES = _env_int("RUNNER_DAILY_ACTIVE_MAX_MINUTES", 120)
DAILY_ACTIONS_MAX = _env_int("RUNNER_DAILY_ACTIONS_MAX", 120)
SESSION_ACTIONS_MAX = _env_int("RUNNER_SESSION_ACTIONS_MAX", 30)
