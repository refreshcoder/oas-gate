"""sitecustomize —— 解释器启动时自动执行，无需改 OAS 一行。

启用：PYTHONPATH=<本目录>  python server.py
禁用：不设 PYTHONPATH，或 OAS_TAP=0

注意：**不在这里发事件**。spawn 子进程此时还没有进程名（Process(name=...)），
提前解析会把账号锁死成 default；账号在首条真实事件时才解析。
"""
import os

if os.environ.get("OAS_TAP", "1") != "0":
    try:
        from oas_tap.hooks.logger_hook import install as _install_logger
        from oas_tap.hooks.queue_hook import install as _install_queue

        _install_logger()
        # 截获 OAS 推给 GUI 的结构化调度数据（script.py:332）
        _install_queue()
    except Exception:
        pass
