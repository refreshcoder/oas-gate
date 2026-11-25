"""在 OAS 仓库内启动**指定账号**的脚本进程（供 gateway 调用）。

## 为什么需要这个 wrapper

`vendor/oas/script.py` 直接运行时是**硬编码**的：

```python
if __name__ == "__main__":
    ensure_ocr_server_started()
    script = Script("oas1")     # ← 写死 oas1，完全忽略命令行参数
    script.loop()
```

所以 `python script.py xiaoB` 实际跑的是 **oas1**，账号名还会被我们的
`OAS_ACCOUNT` 环境变量误标成 xiaoB——**事件会挂到错误的账号下**。

OAS 真正接收账号名的入口是它自己的子进程函数：

```python
# module/server/script_process.py:123
def func(config: str, state_queue: multiprocessing.Queue, log_pipe_in) -> None:
```

它做的事与 script.py 的 main 等价（建 log、起 Script、loop），只是账号名作为参数。

本 wrapper 用同样的入口启动，**不修改 OAS 任何文件**。

注意：`func` 内部会调用 `log_pipe_in.send(...)`、`log_pipe_in.close()`、
`state_queue.put(...)`，**传 None 会直接崩**。所以这里造一对真实但没人读的
Pipe/Queue——数据丢弃即可，我们不用它们（tap 走日志落盘）。

## 安全

- 不 import 任何会改变全局状态的东西
- 信号处理交给 OAS 的 `func`（它注册了 SIGTERM 优雅退出）
"""
import os
import sys


def main(argv: list[str]) -> int:
    if len(argv) < 2:
        print("usage: oas_runner.py <config_name>", file=sys.stderr)
        return 2
    config = argv[1]

    # 本文件在 gateway/engine/ 下，sys.path[0] 不是 OAS 根目录；
    # OAS 的模块以 `module.xxx` / `tasks.xxx` 形式 import，必须把 OAS 根放进最前。
    oas_root = os.getcwd()
    if oas_root not in sys.path:
        sys.path.insert(0, oas_root)

    # 与 script.py 的 __main__ 保持一致：先确保 OCR 服务
    try:
        from script import ensure_ocr_server_started
        ensure_ocr_server_started()
    except Exception:
        pass

    import multiprocessing as mp

    from module.server.script_process import func

    # func 内部一定要用这两个对象（send/close/put），不能传 None。
    # 造真实的实例但不读，让数据自然丢弃即可。
    state_queue = mp.Queue()
    log_pipe_out, log_pipe_in = mp.Pipe(False)

    try:
        func(config=config, state_queue=state_queue, log_pipe_in=log_pipe_in)
    finally:
        for closer in (log_pipe_in, log_pipe_out):
            try:
                closer.close()
            except Exception:
                pass
        try:
            state_queue.close()
        except Exception:
            pass
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
