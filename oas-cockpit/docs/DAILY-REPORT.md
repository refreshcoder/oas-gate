# 每日 0 点日报

> 每天 00:00 推一条「昨天」的汇总：任务次数 / 成功率 / 耗时 / 失败任务 / 资源收益 / 错误码。

## 1. 一条命令拿到日报

```bash
# markdown（直接发 Server 酱）
curl -s "http://127.0.0.1:8765/api/report/daily?format=text"

# 指定日期 / 指定账号 / JSON
curl -s "http://127.0.0.1:8765/api/report/daily?date=2026-12-08&aid=LEVEL"
```

输出示例（真实数据）：

```markdown
## OAS 日报 · 2026-12-08

**合计**：71 次任务 · 成功 54 · 失败 17 · 成功率 76.1%

**LEVEL**
- 任务：52 次（成功 35 · 失败 17 · 成功率 67.3%）
- 耗时：平均 2m04s，最久 RyouToppa 5m29s
- 失败任务：WantedQuests×13 · DemonEncounter×4
- 收益：金币 +1,000,000 · 勾玉 +416 · 体力 +1,000
- 错误：GAME_CRASHED×14 · HUMAN_TAKEOVER×8 · UNKNOWN_SCREEN×3
```

## 2. 定时推送

```bash
# 先演练：只打印，不推送
./scripts/daily-report.sh --dry-run

# 正式：SC3_KEY 就是 Server 酱的 SendKey
SC3_KEY=sctpXXXX ./scripts/daily-report.sh
```

宿主机 cron（00:00:30 而不是 00:00:00，留半分钟让跨零点的快照落库）：

```cron
30 0 * * * SC3_KEY=sctpXXXX /root/oas-gate/scripts/daily-report.sh >> /var/log/oas-report.log 2>&1
```

Unraid 用「User Scripts」插件，同样一行，频率选 daily。

> 为什么不再让日报脚本自己算：口径只留一份（gateway），推送脚本只负责搬运。
> 这样网页上的「今日」和历史页、和推送到手机的日报，永远是同一组数字。

## 3. 统计口径（也是之前失准的原因）

| 指标 | 口径 | 以前的问题 |
|---|---|---|
| 任务次数 | 当天 `task.finished` 条数 | 用的是「网关进程启动以来」的计数器（跨天不清零、重启归零），LEVEL 显示 271，实际 52 |
| 成功率 | `ok / (ok + fail)`，自然日 00:00 切分 | 用「最近 24 小时」，把昨晚的运行算进今天（67.9% vs 67.3%）；且 `skip/abort/unknown` 口径不一致 |
| 任务/耗时 | `task.started` 与 `task.finished` **按任务名配对** | 只用一个 open 槽，并发/乱序时任务名和耗时串号 |
| 缺失 result | 记为 `unknown`，只统计、不进成功率分母 | `d.get("result") or "ok"` 恒等 ok，未知被算成成功 |
| 收益 | `RES_SNAPSHOT` 日志首尾差（见下） | 缺字段当 0、同值快照累加、基线取错 |
| 账号列表 | `config/*.json` 顶层含 `script` 才算账号 | 把 `meta_demon_state_*.json` 当账号，日报和账号墙多出「0 次任务」的假账号 |

## 4. 收益是怎么算的

OAS 的 `local-patches` 在空闲/任务间隙会打一行资源快照（60s 节流）：

```
RES_SNAPSHOT gold=112999999 jade=29103 ap=37000     # 庭院页
RES_SNAPSHOT ticket=10 paper=20 jade=29103          # 召唤页
```

日报的做法：

- **按字段各取各的**：庭院页没有 `ticket/paper`，召唤页没有 `gold/ap`；
  某字段当天没出现就整条不展示 —— 绝不能当 0，否则会算出 `-112999999`。
- **同值快照只取首尾**，不做累加（60s 一条、站着不动时值完全一样）。
- **基线** = 当天 00:00 前最后一条（往前找 12 小时）；当天没有更早的快照时，
  退回「当天第一条」并标记 `baseline=open`（JSON 里有，文案不炫耀）。
- 收益 = 当天最后一条 − 基线，**可以是负数**（花掉了体力/勾玉）。

### 没有收益或数字可疑时

| 现象 | 原因 | 处理 |
|---|---|---|
| 某个账号没有「收益」行 | 当天没停在庭院/召唤页，或快照被 OCR 失败吞掉 | 正常，不做假数据 |
| 收益明显偏小 | 基线是 `open`（网关/引擎当天重启过，00:00 前没有快照） | 看 JSON 的 `baseline` 字段 |
| 收益为负 | 当天消耗大于产出（体力/勾玉） | 正常 |
| 数字整体偏 8 小时 | gateway 跑在 UTC 容器里 | 设 `OAS_TZ=Asia/Shanghai` 后重启 gateway |

## 5. 测试

```bash
# 纯函数 + 临时 events 表，不依赖真机和网络
python3 gateway/tests_report.py     # 8 项：快照解析、按天收益、缺字段、open 基线、错误归组、渲染
python3 gateway/tests_history.py    # 8 项：自然日窗口、N 个桶、unknown 不算成功、按任务配对
```

两个文件都会被 `./scripts/test-all.sh gateway` 自动发现。
