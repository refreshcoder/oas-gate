"""回归用例：完全由真实 OAS 源码/输出驱动。见 ../CALIBRATION.md"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from oas_tap.parsers.logs import classify  # noqa: E402

CASES = [
    # (level, message, expected event types)
    ("INFO",  "Scheduler: Start task `Orochi`",                    ["task.started"]),
    ("INFO",  "Scheduler: End task `Orochi`",                      ["task.finished"]),
    ("INFO",  "[bold]<<< OROCHI >>>[/bold]",                       ["log"]),
    ("INFO",  "──────────────────── BATTLE ────────────────────",  ["log"]),
    ("INFO",  "════════════════════ START ════════════════════",   ["log"]),
    ("INFO",  "════════════════════════════════════════════",      []),
    ("INFO",  "[Config] oas1",                                     ["log"]),
    ("ERROR", "EmulatorNotRunningError: 模拟器未响应",              ["error", "log"]),
    ("ERROR", "GameStuckError: stuck",                            ["error", "log"]),
    ("CRITICAL", "Task `Orochi` failed 3 or more times.",
     ["error", "state.changed", "log"]),
    ("CRITICAL", "Request human takeover",                         ["error", "log"]),
    ("INFO",  "CampaignEnd",                                       ["log"]),
    ("ERROR", "CampaignEnd",                                       ["error", "log"]),
    ("INFO",  "没有错误，一切正常",                                  ["log"]),
    ("INFO",  "Start scheduler loop: oas1",                        ["log"]),
]


def test_cases():
    fails = []
    for lvl, msg, expect in CASES:
        got = [t for t, _ in classify(lvl, msg)]
        if got != expect:
            fails.append((lvl, msg, got, expect))
    assert not fails, "\n".join(
        f"{lvl} {msg!r}: got {g}, expect {e}" for lvl, msg, g, e in fails)


def test_attr_not_mangled():
    """OAS 的 logger.attr() 输出 `[Config] oas1`，方括号不是 rich markup。"""
    got = classify("INFO", "[Config] oas1")
    assert got[0][1]["text"] == "[Config] oas1", got


def test_markup_stripped():
    got = classify("INFO", "[bold]<<< OROCHI >>>[/bold]")
    text = got[0][1]["text"]
    assert text == "OROCHI", text
    assert "[bold]" not in text


def test_error_codes():
    assert classify("ERROR", "EmulatorNotRunningError")[0][1]["code"] == "EMULATOR_UNREACHABLE"
    assert classify("ERROR", "GameStuckError")[0][1]["code"] == "GAME_CRASHED"
    assert classify("ERROR", "GamePageUnknownError")[0][1]["code"] == "UNKNOWN_SCREEN"
    assert classify("ERROR", "CampaignNameError")[0][1]["code"] == "CONFIG_INVALID"


def test_fail3x_emits_state_change():
    got = dict(classify("CRITICAL", "Task `X` failed 3 or more times."))
    assert "state.changed" in got
    assert got["state.changed"]["to"] == "NEEDS_HUMAN"
    assert got["error"]["code"] == "HUMAN_TAKEOVER"


# ---------------- reader（续行 / 横幅）----------------
def test_reader_merges_continuation():
    import tempfile, os
    from oas_tap.parsers.reader import iter_records
    content = (
        "2026-11-22 05:05:42.884 | script.py:0638 | INFO | module_path: /app/OAS/tasks/X, module_name: \n"
        "script_task\n"
        "2026-11-22 05:05:42.886 | costume_base.py:0109 | INFO | Current task: X\n"
    )
    fd, path = tempfile.mkstemp(suffix=".txt")
    os.write(fd, content.encode()); os.close(fd)
    try:
        recs = list(iter_records(path))
        assert len(recs) == 2, recs
        assert "script_task" in recs[0][4], recs[0]
        assert recs[1][4] == "Current task: X"
    finally:
        os.unlink(path)


def test_reader_banner_not_attached():
    """横幅块不能粘到上一条消息尾巴上（真实日志的 Error: 0 之后就跟横幅）。"""
    import tempfile, os
    from oas_tap.parsers.reader import iter_records
    content = (
        "2026-11-11 11:40:56.806 | logger.py:0354 | ERROR | Error: 0\n"
        + "═" * 40 + "\n"
        "──────────────── START ────────────────\n"
        + "═" * 40 + "\n"
        "2026-11-11 11:41:00.000 | script.py:0771 | INFO | Scheduler: Start task `X`\n"
    )
    fd, path = tempfile.mkstemp(suffix=".txt")
    os.write(fd, content.encode()); os.close(fd)
    try:
        recs = list(iter_records(path))
        msgs = [r[4] for r in recs]
        assert "Error: 0" in msgs, msgs
        assert not any("START" in m for m in msgs), msgs
    finally:
        os.unlink(path)


def test_noise_not_error():
    for msg in ["第[1]次检查寮收获寮收获,失败", "Error: 0", "Error: 1", "Possible reason #1: blah"]:
        got = classify("ERROR", msg)
        assert all(t != "error" for t, _ in got), (msg, got)


def test_warning_not_error():
    """真实日志里 WARNING 多为重试计数，一律不产生 error 事件。"""
    got = classify("WARNING", "第[2]次检查寮收获寮收获,失败")
    assert all(t != "error" for t, _ in got), got
    got2 = classify("WARNING", "GameStuckError: stuck")
    assert all(t != "error" for t, _ in got2), got2


# ---------------- step 聚合 ----------------
def test_step_dedup_and_throttle():
    """紧邻重复只发一次；节流期间的新 step 在 tick 时补发，带 collapsed。"""
    from oas_tap.parsers.steps import StepTracker
    now = [0.0]
    st = StepTracker(min_interval=2.0, clock=lambda: now[0])
    st.reset("X")
    assert st.feed("UI GOTO PAGE_GUILD")["step"] == "前往 寮"
    assert st.feed("UI GOTO PAGE_GUILD") is None      # 紧邻重复
    assert st.feed("START UTILIZE") is None           # 节流中 -> 挂起
    assert st.feed("HARVEST") is None                 # 覆盖挂起项
    now[0] = 2.1
    got = st.tick()
    assert got["step"] == "收获" and got["collapsed"] == 2, got


def test_step_force_flush_at_task_end():
    from oas_tap.parsers.steps import StepTracker
    now = [0.0]
    st = StepTracker(min_interval=2.0, clock=lambda: now[0])
    st.reset("X")
    st.feed("UI GOTO PAGE_GUILD")
    st.feed("UI GOTO PAGE_MAIN")      # 节流挂起
    assert st.tick() is None           # 未到点
    got = st.tick(force=True)          # 任务结束强冲
    assert got and got["step"] == "前往 主界面", got


def test_step_humanize():
    from oas_tap.parsers.steps import humanize
    assert humanize("UI GOTO PAGE_MAIN") == "前往 主界面"
    assert humanize("START WANTED QUESTS") == "开始悬赏封印"
    assert humanize("HARVEST") == "收获"
    assert humanize("APP LOGIN") == "登录游戏"


def test_step_from_raw_markup():
    """hook 拿到的是原始文本（含 rich 标签），feed_raw 要能认出来。"""
    from oas_tap.parsers.steps import StepTracker
    st = StepTracker(min_interval=0.0)
    st.reset("X")
    got = st.feed_raw("[bold]<<< UI GOTO PAGE_GUILD >>>[/bold]")
    assert got and got["step"] == "前往 寮", got
    assert st.feed_raw("not a step") is None


# ---------------- schedule.changed ----------------
def test_queue_hook_captures_schedule():
    """hook 要能从 multiprocessing.Queue.put 截获 OAS 的 {"schedule": ...}。"""
    import multiprocessing, tempfile, os, json, glob
    os.environ["OAS_TAP"] = "1"
    d = tempfile.mkdtemp()
    os.chdir(d)
    import importlib
    import oas_tap.emitter as em
    importlib.reload(em)
    em._singleton = em.Emitter(account="schedtest", enabled=True)
    import oas_tap.hooks.queue_hook as qh
    importlib.reload(qh)
    qh._last["fp"] = None
    qh.install()
    try:
        from oas_tap.emitter import get_emitter
        q = multiprocessing.Queue()
        sched = {"running": {"name": "Orochi", "next_run": "2026-11-25 13:00:00"},
                 "pending": [], "waiting": []}
        q.put({"schedule": sched})
        q.put({"schedule": sched})     # 完全重复，应被去重
        import time as _t; _t.sleep(0.1)
        files = glob.glob("log/events/schedtest/*.ndjson")
        assert files, "没有产出事件文件"
        evts = [json.loads(l) for f in files for l in open(f) if l.strip()]
        sc = [e for e in evts if e["type"] == "schedule.changed"]
        assert len(sc) == 1, f"应只上报 1 条（去重），实际 {len(sc)}"
        assert sc[0]["data"]["running"]["name"] == "Orochi"
    finally:
        qh.uninstall()
        os.environ.pop("OAS_TAP", None)


def test_device_errors_map_to_emulator_unreachable():
    """真实容器运行发现：设备类错误曾被错误归到 UNKNOWN_SCREEN。

    来自真实 OAS 的日志：
      CRITICAL No available device found, auto device detection cannot work, ...
    """
    from oas_tap.parsers.logs import classify
    for msg in [
        "No available device found, auto device detection cannot work, please set an exact serial",
        "Retry list_package() failed",
        "adb connect failed",
    ]:
        got = [d for t, d in classify("CRITICAL", msg) if t == "error"]
        assert got and got[0]["code"] == "EMULATOR_UNREACHABLE", (msg, got)


def test_takeover_is_human_takeover_not_state_name():
    """错误码不能复用状态名 NEEDS_HUMAN（语义重载）。"""
    from oas_tap.parsers.logs import classify
    got = [d for t, d in classify("CRITICAL", "Request human takeover") if t == "error"]
    assert got and got[0]["code"] == "HUMAN_TAKEOVER", got


def test_device_signals():
    """设备健康信号识别（用真实日志原文）。

    这些不是"错误"，而是设备层指标：
      [Package_name] com.android.launcher3 -> 游戏退回桌面
      Received pure black screenshots      -> 模拟器息屏/无响应
    """
    from oas_tap.parsers.logs import match_device_signal

    cases = [
        ('[Package_name] com.netease.onmyoji', 'package'),
        ('[Package_name] com.android.launcher3', 'package'),
        ('Game not running', 'game_stopped'),
        ('Received pure black screenshots from emulator, color: (0.0, 0.0, 0.0)', 'black_screen'),
        ('Screenshot is pure black, the emulator screen may be asleep', 'black_screen'),
        ('AdbTimeout: shell dumpsys', 'adb_timeout'),
    ]
    for text, want in cases:
        got = match_device_signal(text)
        assert got and got[0] == want, (text, got)

    # 普通日志不能误判
    for text in ('UI GOTO PAGE_MAIN', '普通的一行', ''):
        assert match_device_signal(text) is None, text


def test_launcher_package():
    from oas_tap.parsers.logs import is_launcher_package
    assert is_launcher_package('com.android.launcher3')
    assert is_launcher_package('com.miui.home')
    assert is_launcher_package('com.android.permissioncontroller')
    assert not is_launcher_package('com.netease.onmyoji')
    assert not is_launcher_package('com.netease.gl')
    assert not is_launcher_package(None)
    assert not is_launcher_package('')


if __name__ == "__main__":
    test_cases(); test_attr_not_mangled(); test_markup_stripped(); test_error_codes()
    test_fail3x_emits_state_change(); test_reader_merges_continuation()
    test_reader_banner_not_attached(); test_noise_not_error(); test_warning_not_error()
    test_reader_merges_continuation(); test_reader_banner_not_attached()
    test_noise_not_error(); test_warning_not_error()
    test_step_dedup_and_throttle(); test_step_force_flush_at_task_end()
    test_step_humanize(); test_step_from_raw_markup()
    test_queue_hook_captures_schedule()
    test_device_errors_map_to_emulator_unreachable()
    test_takeover_is_human_takeover_not_state_name()
    test_device_signals()
    test_launcher_package()
    print(f"all {len(CASES)} cases + reader/noise assertions passed")
