"""配置写入的落点：优先走 OAS 自己的接口（契约 §6 决策 3）。

**为什么不能自己写 json**：

OAS 的 `ConfigModel.script_set_arg()`（`config_model.py:361`）在设置参数后会调用
`self.save()`，再由 OAS 的文件监听触发重载。如果我们绕过它直接改 `config/*.json`：

1. 运行中的引擎**感知不到**改动（它持有自己的内存副本）；
2. OAS 的 pydantic 校验被跳过，可能写进去非法值；
3. 下次引擎自己 save 时会把我们的改动**覆盖掉**。

所以正确顺序是：先调 OAS 的 `PUT /{script}/{task}/{group}/{argument}/value`，
失败再降级到直接写文件（离线场景）。

OAS 接口（`module/server/script_router.py:124`）：

    PUT /{script_name}/{task}/{group}/{argument}/value?types=<type>&value=<value>

其中 key 的三段与 FormSchema 的 `组.字段` 对应关系：
    "Alas.Optimization.ScreenshotInterval"
      -> script_name="alas", task="optimization", group=?, argument="screenshot_interval"

OAS 用 `convert_to_underscore()` 做转换，我们对 key 做同样的拆分。
"""
from __future__ import annotations

import urllib.error
import urllib.parse
import urllib.request


# args.json 的顶层组名 -> ConfigModel 里的 task 属性名
#
# 核实自 OAS 源码：
#   `module/device/screenshot.py:159` -> self.config.script.optimization.screenshot_interval
# 即 `Alas.Optimization.X` 对应 task="script", group="optimization", argument="x"。
# `Alas` 只是 args.json 里容纳 script 段的名字，不是 ConfigModel 的属性。
_TASK_ALIAS = {
    "Alas": "script",
    "General": "script",
    "Scheduler": "scheduler",
    "Emulator": "script",
}


def _convert_underscore(text: str) -> str:
    """与 OAS 的 convert_to_underscore() 同规则：大驼峰 -> 下划线。"""
    if "_" in text:
        return text
    text = text.replace(" ", "")
    out = []
    for i, ch in enumerate(text):
        if ch.isupper():
            if i > 0 and (text[i - 1].islower() or (i < len(text) - 1 and text[i + 1].islower())):
                out.append("_")
            out.append(ch.lower())
        elif ch.isdigit():
            if i > 0 and (text[i - 1].isalpha() or (i < len(text) - 1 and text[i + 1].isalpha())):
                out.append("_")
            out.append(ch)
        else:
            out.append(ch)
    return "".join(out)


def split_key(key: str) -> tuple[str, str, str] | None:
    """FormSchema 的 key -> OAS 的 (task, group, argument)。

    "Alas.Optimization.CombatScreenshotInterval"
      -> ("script", "optimization", "combat_screenshot_interval")
    """
    parts = key.split(".")
    if len(parts) == 2:
        # 只有两段的（如 Scheduler.Enable）：OAS 里是 script.scheduler.enable 之外的
        # 顶层调度器字段，group 与 task 同名
        head, argument = parts
        g = _convert_underscore(head)
        return _TASK_ALIAS.get(head, g), g, _convert_underscore(argument)
    if len(parts) < 2:
        return None
    head, group, argument = parts[0], parts[1], parts[-1]
    task = _TASK_ALIAS.get(head, _convert_underscore(head))
    return task, _convert_underscore(group), _convert_underscore(argument)


def push_to_oas(base_url: str, script_name: str, key: str, value, types: str = "string",
                timeout: float = 5.0) -> tuple[bool, str]:
    """调用 OAS 的 set-arg 接口。返回 (ok, message)。

    OAS 端点（`module/server/script_router.py:124`）：
        PUT /api/script/{script_name}/{task}/{group}/{argument}/value?types=&value=
    """
    tri = split_key(key)
    if tri is None:
        return False, f"key 格式不对：{key}"
    task, group, argument = tri

    qs = urllib.parse.urlencode({"types": types, "value": _stringify(value)})
    # 路径是 `/{script_name}/{task}/{group}/{argument}/value`：不带 /api，也没有
    # 字面的 `script` 段（script_name 自己就是配置名，task 才可能是 script）。
    # 写错 → 对真实 OAS 稳定 404，表现为「保存后仍提示引擎未连接」。
    url = (f"{base_url.rstrip('/')}/"
           f"{urllib.parse.quote(script_name)}/{urllib.parse.quote(task)}/"
           f"{urllib.parse.quote(group)}/{urllib.parse.quote(argument)}/value?{qs}")
    req = urllib.request.Request(url, method="PUT")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            body = r.read().decode("utf-8", "replace")
            if r.status == 200 and body.strip().lower() not in ("false",):
                return True, "ok"
            return False, f"OAS 返回 {r.status} / {body[:80]}"
    except urllib.error.HTTPError as e:
        return False, f"OAS 拒绝（{e.code}）：{e.read()[:120].decode('utf-8', 'replace')}"
    except Exception as e:  # noqa: BLE001
        return False, f"连不上 OAS：{e}"


def _stringify(v) -> str:
    if isinstance(v, bool):
        return "true" if v else "false"
    if v is None:
        return ""
    return str(v)


def infer_types(kind: str | None) -> str:
    """FormSchema 的 widget 类型 -> OAS 的 types 参数。"""
    return {
        "switch": "boolean",
        "number": "number",
        "time": "date_time",
        "select": "string",
        "text": "string",
    }.get(kind or "", "string")
