"""启动入口：验证不再用 script.py（其 __main__ 写死 oas1）。"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

OAS = Path(__file__).resolve().parents[1] / "vendor" / "oas"
GATEWAY = Path(__file__).resolve().parents[0]      # tests_runner.py 就在 gateway/ 下
RUNNER = GATEWAY / "engine" / "oas_runner.py"


def test_script_py_hardcodes_oas1():
    """守护性测试：一旦上游改了 script.py 的硬编码行为，这里会失败提醒我们。

    `vendor/oas/script.py` 的 __main__ 是 `Script("oas1")`，命令行参数无效。
    这是不能直接用 `python script.py <account>` 的原因。
    """
    src = (OAS / "script.py").read_text(encoding="utf-8")
    tail = src[src.rindex("if __name__"):]
    assert 'Script("oas1")' in tail or "Script('oas1')" in tail, \
        "上游已修改 script.py 的启动逻辑，可重新评估是否还需要 wrapper"


def test_runner_exists_and_takes_account():
    assert RUNNER.exists()
    src = RUNNER.read_text(encoding="utf-8")
    # 必须用 OAS 自己的 func 入口
    assert "script_process import func" in src
    # 必须传真实的 queue/pipe（func 内部会 send/close/put，传 None 会崩）
    assert "mp.Queue()" in src and "mp.Pipe" in src


def test_proc_uses_runner_not_script_py():
    from engine.proc import ProcManager
    m = ProcManager(oas_root=OAS)
    assert m._runner == RUNNER
    assert m._runner.exists()
    src = (GATEWAY / "engine" / "proc.py").read_text(encoding="utf-8")
    assert '"script.py", account' not in src, "proc.py 不应再用 script.py 直接启动"


if __name__ == "__main__":
    fns = [(k, v) for k, v in sorted(globals().items()) if k.startswith("test_")]
    for name, fn in fns:
        fn(); print(f"✓ {name}")
    print(f"\n{len(fns)} passed")
