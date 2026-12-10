"""OAS 的 HTTP 客户端：读活模型、写单个参数。

路由都在根路径（`module/server/app.py` 既没有 prefix 也没有 root_path）：

    GET  /script_menu
    GET  /{acc}/{task}/args
    PUT  /{acc}/{task}/{group}/{argument}/value?types=<oas类型>&value=<值>

注意 `types` 必须是 **OAS 自己的类型名**（boolean / integer / number / string /
enum / date_time / time / time_delta / multi_line），不是前端 widget 类型：
`script_router.py` 按它做值转换，认不出的走 `case _: pass`（原样当字符串）。
"""
from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request

TIMEOUT = 8.0


def _get(base: str, path: str, timeout: float = TIMEOUT):
    with urllib.request.urlopen(base.rstrip("/") + path, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def fetch_menu(base: str, timeout: float = TIMEOUT) -> tuple[bool, object]:
    """-> (ok, {分类: [任务名…]})"""
    try:
        return True, _get(base, "/script_menu", timeout)
    except Exception as e:  # noqa: BLE001
        return False, f"连不上 OAS：{e}"


def fetch_args(base: str, acc: str, task: str,
               timeout: float = TIMEOUT) -> tuple[bool, object]:
    """-> (ok, {分组: [字段…]})；值就是该账号当前的配置值。"""
    try:
        return True, _get(base, f"/{urllib.parse.quote(acc)}/{urllib.parse.quote(task)}/args",
                          timeout)
    except Exception as e:  # noqa: BLE001
        return False, f"连不上 OAS：{e}"


def split_key(key: str) -> tuple[str, str, str] | None:
    """"orochi.scheduler.enable" -> ("orochi", "scheduler", "enable")

    FormSchema 的 key 就是 OAS 的命名空间，也是配置文件里的 JSON 路径 —— 两边一致，
    不需要任何改名表（旧代码那套 Alas->script / Emulator->device 的猜测正是 bug 源头）。
    """
    parts = str(key).split(".")
    if len(parts) < 3:
        return None
    return parts[0], ".".join(parts[1:-1]), parts[-1]


def _stringify(v) -> str:
    if isinstance(v, bool):
        return "true" if v else "false"
    if v is None:
        return ""
    return str(v)


def set_arg(base: str, acc: str, task: str, group: str, argument: str, value,
            types: str = "string", timeout: float = TIMEOUT) -> tuple[bool, str]:
    """调 OAS 的 set-arg。成功返回 (True, "ok")。

    OAS 的语义：字段不存在时返回 **200 + false**（不是 4xx），所以必须看响应体。
    """
    qs = urllib.parse.urlencode({"types": types, "value": _stringify(value)})
    url = (f"{base.rstrip('/')}/{urllib.parse.quote(acc)}/{urllib.parse.quote(task)}/"
           f"{urllib.parse.quote(group)}/{urllib.parse.quote(argument)}/value?{qs}")
    req = urllib.request.Request(url, method="PUT")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            body = r.read().decode("utf-8", "replace").strip()
        if body.lower() == "true":
            return True, "ok"
        return False, f"OAS 返回 {body[:80] or '(空)'}"
    except urllib.error.HTTPError as e:
        return False, f"OAS 拒绝（{e.code}）：{e.read()[:120].decode('utf-8', 'replace')}"
    except Exception as e:  # noqa: BLE001
        return False, f"连不上 OAS：{e}"


def script_action(base: str, acc: str, action: str, timeout: float = 15.0) -> tuple[bool, str]:
    """调 OAS 的 /{acc}/start|stop（容器模式下由 OAS 服务管理脚本进程）。

    OAS 的路由成功时返回空 body；失败通常是连接错误。
    """
    if action not in ("start", "stop"):
        return False, f"不支持的动作 {action}"
    url = f"{base.rstrip('/')}/{urllib.parse.quote(acc)}/{action}"
    try:
        with urllib.request.urlopen(url, timeout=timeout) as r:
            r.read()
        return True, "ok"
    except Exception as e:  # noqa: BLE001
        return False, f"调用 OAS {action} 失败：{e}"
