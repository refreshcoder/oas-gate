# Tap 日志规则校准（按 OAS 真实源码）

> 证据基线：`refreshcoder/OnmyojiAutoScript` @ **69b7ca1a**（2026-11-09）
> 注意：`docs/TASKS.md` 里记的 `901a632` **在仓库历史中不存在**，行号引用一律以本文件为准。

---

## 1. 为什么必须按源码校准

最初按「`===== 任务名 =====` 分隔线」写规则，但读源码后发现：

`module/logger.py:303`
```python
def hr(title, level=3):
    title = str(title).upper()
    if level == 1:  logger.rule(title, characters='═'); logger.info(title)
    if level == 2:  logger.rule(title, characters='─'); logger.info(title)
    if level == 3:  logger.info(f"[bold]<<< {title} >>>[/bold]", extra={"markup": True})
    if level == 0:  logger.rule(characters='═'); logger.rule(title, characters='─'); logger.rule(characters='═')
```

**`hr()` 的默认 level 是 3**，输出 `<<< TITLE >>>`（带 rich markup），
不是 `====` 分隔线。旧规则会漏掉绝大多数任务边界。

实测真实输出：
```
INFO │ <<< OROCHI >>>
──────────────────────────────────── BATTLE ────────────────────────────────────
INFO │ BATTLE
════════════════════════════════ START ════════════════════════════════════════
```

---

## 2. 可靠的锚点（不要用装饰线）

`script.py:703 / 711` 是**格式固定**的任务边界，扩展名、模板字符串都是写死的：

```python
logger.info(f'Scheduler: Start task `{task}`')   # 703
...
logger.info(f'Scheduler: End task `{task}`')     # 711
```

这两行是最可信的信号，解析正则：
```python
_TASK_START = re.compile(r"Scheduler: Start task `([^`]+)`")
_TASK_END   = re.compile(r"Scheduler: End task `([^`]+)`")
```

**坑**：`Scheduler: End task` **无论成败都会打**（`script.py:711` 在 `run()` 返回后无条件执行）。
所以不能据此判定 `result: ok`。

---

## 3. 成败判定

`run()` 的返回路径（`script.py`）：

| 路径 | 返回 | 日志特征 |
|---|---|---|
| `except TaskEnd` | `True` | 无错误日志 |
| `except GameNotRunningError` | `True`（会 task_call Restart） | `GameNotRunningError` |
| `except (GameStuckError, GameTooManyClickError)` | `False` | `Game stuck...` |
| `except GameBugError` | `False` | `An error has occurred...` |
| `Scheduler: End task` | — | **总是**打印 |

实现方式：hook 里维护 `{task, failed}`，期间出现任何 `error` 事件就置 `failed`，
`task.finished` 时据此出 `result: ok|fail`。已实测：干净任务 → `ok`，出错任务 → `fail`。

---

## 4. 错误码映射

`module/exception.py` 的异常类 → 契约 `error.data.code`：

| 异常类 | code | actions |
|---|---|---|
| `EmulatorNotRunningError` | `EMULATOR_UNREACHABLE` | reconnect / open_emulator / switch_device |
| `GameStuckError` / `GameTooManyClickError` / `GameBugError` / `GameNotRunningError` | `GAME_CRASHED` | restart_game / restart_emulator |
| `GamePageUnknownError` / `MapDetectionError` / `MapWalkError` | `UNKNOWN_SCREEN` | view_screenshot / skip / rescan |
| `CampaignEnd` | `RESOURCE_EMPTY` | stop_today / switch_routine |
| `CampaignNameError` | `CONFIG_INVALID` | open_config / use_recommended |

```python
CampaignEnd   # exception.py:1   —— 但它是"正常结束"，只在 ERROR 级别才算错
```

**坑**：`CampaignEnd` 出现在 INFO 里是正常的任务收尾，不能算错误。

### 人工接管（最重要的信号）

`script.py:722-727`：
```python
logger.critical(f"Task `{task}` failed 3 or more times.")
logger.critical('Request human takeover')
```
→ `error(code=NEEDS_HUMAN)` + `state.changed(to=NEEDS_HUMAN)`
这是 UI 处方卡片的触发源，**优先级最高**。

---

## 5. 文本清洗

OAS 用 rich，日志里会带 markup：

| 原始 | 清洗后 |
|---|---|
| `[bold]<<< OROCHI >>>[/bold]` | `OROCHI` |
| `───── BATTLE ─────` | `BATTLE` |
| `═══════════════════`（纯线） | 「丢弃，不产生事件」 |

正则：`_RICH_TAG = re.compile(r"\[/?[a-zA-Z][\w ]*\]")`

---

## 6. 回归用例（15 条，全过）

见 `oas-tap/tests/test_parsers.py`，由真实 OAS logger 输出驱动：

```bash
cd oas-tap && python3 -m pytest tests/ -q
# 或直接跑
python3 tests/test_parsers.py
```

覆盖：任务起止、`hr()` 四种 level、纯装饰线、异常类名、三次失败+接管、
`CampaignEnd` 的 INFO/ERROR 两态、中文否定词（`没有错误`）。

---

## 7. 仍存在的风险

1. **`failed 3 or more times` 的阈值写死在 OAS**，若上游改成变量则正则失效。
2. **子任务边界**（如 `logger.hr('Battle', 2)`）当前只记为 `log`，没有聚合成 `task.step`。
   要做的话需要额外规则，且容易误判——建议先观察真实日志再定。
3. **打包版 exe** 不会加载 `sitecustomize`，本方案失效。
4. **多账号共用一个进程** 时账号名会混（OAS 是一账号一进程，通常不会）。


---

# 第二轮：真实日志校准（84 个文件 / 52 万条记录）

数据：用户提供的 `oas-logs-20261124-text.zip`，84 个 `log/*.txt`（2026-11-10 ~ 11-24）。

## 真实数据推翻了三个假设

### 假设 1 错：`WARNING` 应该算错误

改前：`error` 事件 **1642** 条，其中 768 条是 WARNING。
最高频的 4 条全是**重试计数**：

```
207  第[1]次检查寮收获寮收获,失败
198  第[2]次检查寮收获寮收获,失败
197  第[3]次检查寮收获寮收获,失败
152  保存详细错误的日志和截图到路径:
```

这些是循环重试的中间态，不是需要人处理的事件。**处方卡片会被淹没**。

→ **修正**：只有 `ERROR`/`CRITICAL` 才产生 `error` 事件；WARNING 一律只走 `log`。
   （验证：真实日志里 `GameStuckError` 只以 ERROR 出现 81 次，WARNING 里从未出现，说明这个分界是对的。）

### 假设 2 错：`Error: N` 是错误

`logger.py:0354` 的 `Error: 0` / `Error: 1`（120+ 次）是脚本进程退出时的**状态码**输出，
发生在 `Script MAVEL process exit` 之后。

```
Script MAVEL process exit
Error: 0
════════════════ START ════════════     ← 这是下一个进程启动的横幅
```

→ **修正**：加入噪音白名单 `^Error:\s*\d+$`、`^Possible reason #\d+:`、`^Script.*process exit`。

### 假设 3 错：一行 = 一条日志

**69,333 行没有时间戳前缀**。分两类：

1. **续行**（绝大多数）：OAS 按 width 折行
   ```
   ... | INFO | module_path: /app/OAS/tasks/X, module_name:
   script_task                                    ← 续行
   ```
2. **横幅块**：`hr(task, level=0)` 打出的三条装饰线

逐行解析会把 `script_task` 当成独立消息，并把横幅粘到上一条尾巴上
（真实产物：`Error: 0 ──────── START ───`）。

→ **修正**：新增 `oas_tap/parsers/reader.py`，`iter_records()` 负责合并续行 +
   整块丢弃横幅。实时 hook 不需要它（收到的已是完整消息）。

## 改前 vs 改后（同一份 84 个真实文件）

| 指标 | 改前 | 改后 |
|---|---|---|
| `error` 事件 | 1642 | **391** |
| 其中 WARNING 噪音 | 768 | 0 |
| 其中重试计数噪音 | ~602 | 0 |
| `task.started` | 1647 | 1647 |
| `task.finished` | 1590 | 1590 |
| 横幅污染 | 有 | 无 |

## 改后的错误码分布（真实数据）

| code | 数量 |
|---|---|
| `GAME_CRASHED` | 152 |
| `UNKNOWN_SCREEN` | 137 |
| `NETWORK` | 59 |
| `NEEDS_HUMAN` | 43 |

任务成败（按「期间是否出现 error」判定）：**ok 1444 / fail 146**（成功率 90.8%）。
最常跑的任务：MetaDemon 609、KekkaiUtilize 273、Restart 213。

这些数值与真实运行体感一致（Restart 频繁、MetaDemon 最重），说明判定逻辑没跑偏。

## 回归

```bash
cd oas-tap && python3 tests/test_parsers.py
# all 15 cases + reader/noise assertions passed
```

新增用例：
- `test_reader_merges_continuation` — 续行拼回上一条
- `test_reader_banner_not_attached` — 横幅不粘尾（`Error: 0` 场景）
- `test_noise_not_error` — `第[N]次...失败` / `Error: 0` / `Possible reason #N` 不算错误
- `test_warning_not_error` — WARNING 不产生 error 事件


---

# 第三轮：task.step 聚合

## 数据

真实日志 84 文件 / 1647 个任务，step 来源是 `logger.hr(title)` 的 level=3 产物 `<<< TITLE >>>`。

每任务 step 数：**median 1 / p90 9 / max 54** —— 量级不大，不需要激进降频。

## 压缩效果（真实时间戳回放）

| 阶段 | 条数 | 相对原始 |
|---|---|---|
| 原始 `<<< >>>` 行 | 5428 | 100% |
| 仅去重（紧邻重复） | 4316 | 79.5% |
| 再去重 + 2s 节流 | 4088 | **75.3%** |
| 每任务平均 | — | 2.48 条 |

**关键发现：噪音主要来自紧邻重复，不是频率。** 原始 step 里 **20.5%（1112 条）是紧邻重复**
（如 `START UTILIZE` 连打 4 次）。节流只额外压掉 4.2%——因为真实步骤本身就隔着好几秒。

所以：**去重是主力，节流只是兜底**，防止某个任务在 1 秒内连刷几十步。

## 聚合规则

1. 紧邻重复只发一次；
2. 发出间隔 >= 2s（契约 §1.1 验收：`task.step` ≤ 1 条/2s）；
3. 被节流的 step **不丢弃**：覆盖挂起项并累加 `collapsed`，由 tick 到点补发；
4. 任务结束时 `tick(force=True)` 强制冲发，保证「最终状态不丢」；
5. 任务内第一条 step 立即发出（不受节流影响）。

## 人类可读化

`<<< UI GOTO PAGE_MAIN >>>` 直接显示太机器化，转成中文：

| 原始 | 显示 |
|---|---|
| `UI GOTO PAGE_MAIN` | 前往 主界面 |
| `UI GOTO PAGE_GUILD` | 前往 寮 |
| `UI GOTO PAGE_EXPLORATION` | 前往 探索 |
| `START WANTED QUESTS` | 开始悬赏封印 |
| `START UTILIZE` | 开始寮任务 |
| `HARVEST` | 收获 |
| `APP LOGIN` | 登录游戏 |
| `APP RESTART` | 重启游戏 |

## 踩到的坑

1. **`classify` 会剥掉 `<<< >>>`**，导致 hook 里用 `_HR3` 匹配不到 —— 改成在**原始文本**上匹配（`feed_raw`）。
2. **`_last_emit` 初始为 0.0**，时钟也从 0 起，第一个 step 被误节流 —— 加 `_started` 标志，首条直通。
3. **任务结束时 `tick()` 因冷却不冲发**，最后一个 step 丢失 —— 加 `force=True`。

## 事件形态

```json
{"type":"task.step","data":{"step":"前往 寮"}}
{"type":"task.step","data":{"step":"收获","collapsed":2}}
```

`collapsed` 仅在被合并时出现，UI 可显示 `×N`。
