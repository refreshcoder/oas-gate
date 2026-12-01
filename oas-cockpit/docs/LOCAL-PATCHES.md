# local-patches 改动清单

> 分支：`refreshcoder/OnmyojiAutoScript` 的 `local-patches`
> 上游：`nearaura/OnmyojiAutoScript`（`master` 是发布轨，`dev` 是开发轨）
> 盘点时间：2026-12-01，本地 tip `8b5229f2`

## 0. 怎么盘出来的（以及为什么没有 commit 列表）

本地 clone 是 **shallow**（`.git/shallow` 只有一行，graft 在 `727b06c3`），
`git log local-patches` 只能看到 3 个 commit，上游 2955 个 commit 的历史对象全部缺失，
`git merge-base local-patches upstream/master` 直接返回空（两条历史不相交）。

所以本清单不是按 commit 整理的，而是按**文件树重建**：

1. `git diff --name-status upstream/master local-patches` → 74 个文件有差异（+3972 / −123）；
2. 对每个文件，在上游 80 个「最后动过它」的 commit 里逐版本比对 blob；
3. 结论：**73 个文件的内容在上游任何历史版本里都不存在**（= 真本地改动，不是「落后上游」），
   剩下 1 个文件是**刻意保留上游旧版**（见 §7）。

规模：74 个文件 = 27 个新增（含 9 个回归测试套件）+ 47 个修改，没有删除。

---

## 1. 设备层 / Linux 兼容（这块是 fork 的立身之本）

| 标记 | 文件 | 改动 |
|---|---|---|
| `YYS-linux-guard` | `module/device/desktop_device.py`、`module/device/device.py` | `desktop_impl` 在模块级 import `win32api/win32gui`，Linux/模拟器一 import 就 `ModuleNotFoundError`；改成延迟 import。`device.py` 补 `app_lost_login()`（`navigator.close_unknown_pages` 无条件调用它，模拟器模式下恒为 False） |
| `YYS-linux-mro-patch` | `module/device/method/nemu_ipc.py` | nemu_ipc 的 MRO 修补 |
| `YYS-screen-asleep-patch` | `module/device/screenshot.py`、`device.py` | 纯黑截帧 = 模拟器息屏，先唤醒再重拍；唤醒**限频**（息屏时每张截图都是黑的，不限频会重拍风暴）；新增 `keep_screen_on()` |
| `YYS-linux-hya-patch` | `tasks/Hyakkiyakou/agent/agent.py`、`slave/hya_device.py` | buff 标记也要能建立 focus（否则概率UP/好友UP 永远拿不到豆）；`window_background`/`window_message`/minitouch 在 Linux/redroid 上不存在，逐项降级 |
| （无标记） | `tasks/DailyTrifles/script_task.py` | 删掉 `from winerror import NOERROR` —— `winerror` 是 Windows 专属模块，Linux 上任务一启动就崩 |

## 2. 调度 / 进程守护

| 标记 | 文件 | 改动 |
|---|---|---|
| `YYS-supervisor-patch` | `module/server/script_process.py`(+99)、`main_manager.py` | 子进程秒退自动拉起：5s 巡检、活过 180s 才重置退避、退避 30/60/120/300/600 封顶 10 分钟、第 1/6/11… 次才推通知；新增 `_drain_state_queue()`、`_notify_restart()` |
| `YYS-await-patch` | `module/server/script_router.py` | 上游漏了 `await` → 协程从未执行，点「启动 / 停止」没反应 |
| `YYS-idle-pending-patch` | `script.py` | 空闲等待也要认 `task_call` 排进来的 pending（典型是 Restart 插队），加防抖避免 `anti_ban` 打开后 5 秒空转 |
| `YYS-restart-survive-patch` | `script.py` | Restart 连败不再直接杀进程 |
| `YYS-res-snapshot` | `script.py` | 空闲等待时顺手抓资源快照（手动停在召唤页也能被抓到） |
| `YYS-sc3-patch` | `module/notify/notify.py`(+54) | onepush 1.3.0 不认识 `serverchan3` 的 `sctp` key → `push()` 抛 AttributeError；自己实现 `_push_serverchan3()` |

## 3. 元鬼王 MetaDemon（最大的一块：+875 行脚本 + 新增 state 持久化）

| 标记 | 改动 |
|---|---|
| `YYS-md-star-multi` / `YYS-md-star-battle` / `YYS-md-star14` | 「只打 1-4 星」布尔开关拆成**逐星多选**：上供侧、打手侧各自独立的星级集合；召唤队列从 2 星之眼起喂 |
| `YYS-md-boss-star` | 留下的鬼王按精确星级过滤（数面板卡片星点，读不出退粗判） |
| `YYS-md-damage-boost` | 5/6 星挑战前校正「2.5 倍伤害」开关（`I_MD_DAMAGE_OFF` / `I_MD_DAMAGE_TEXT`） |
| `YYS-md-entry` / `YYS-md-poster` | 集结面板专用资产（分享鬼王不再无限连点）；`任务/MetaDemon/md/*.png` 一批新模板 |
| （无标记） | 新增「只召唤并分享」模式（`ShareConfig`/`ShareStar`）：分享给指定好友、多星级过滤、轮询间隔、每日最长运行次数 |
| （无标记） | 打手模式疲劳暂停（阈值建议 70，每 1 分钟复查，最长等 30 分钟）、每日最大鬼王数（按服务器 9 点刷新） |
| （无标记） | 新增 `tasks/MetaDemon/state.py`：`MetaDemonState` 每日计数落盘（本地 `config/meta_demon_state_*.json`） |
| （无标记） | `assets/i18n/*.json`(+39/+46)、`module/config/i18n/*.xml`(+13/+11)、`config/template.json`(+8)：所有新开关的文案与 schema |

## 4. 八岐大蛇 / 战斗结算

| 标记 | 文件 | 改动 |
|---|---|---|
| `YYS-orochi-member-timeout` | `tasks/Orochi/script_task.py`(+77) | 队员模式等不到队长的上限 90s、软跳过（不计 failure_record）、15 分钟后重试、1 小时才推一次通知；常量提成类属性方便调参 |
| `YYS-soul-drop-event-patch` | `tasks/Component/GeneralBattle/`、`tasks/GameUi/default_pages.py`、`tasks/Orochi/script_task.py` | 2026-11-28 起「时运加成」选御魂弹窗：新增 `I_EVENT_SOUL_CLOSE`，`battle_wait`/`battle_wait_v2`/奖励页 hook 里先点掉弹窗再点奖励（否则 9 次无效点击 → `GameTooManyClickError: C_REWARD`，两台号同时卡死） |
| （2026-12-01 新增） | `module/atom/image.py`、`GeneralInvite/*`、`Exploration/solo.py` | 好友页签判定：`RuleImage` 全局 +2px 外扩把页签棕边算进均值 → 判定恒 False → 连点 `I_FLAG_1_OFF` → 任务失败。新增 `match_mean_color_unexpanded()`；`I_FLAG_2_ON` roi 还原成 `(471,128,54,18)` 并重截模板（upstream #1844） |

## 5. 登录 / 重启 Restart

| 标记 | 改动 |
|---|---|
| `YYS-login-badge-patch` | 登录页左下角「适龄提示」徽章随客户端版本变（8+ / 16+），两套模板都认 |
| `YYS-cg-skip-patch v2` | 开场 CG 跳过改成「认出 CG 再认按钮」，不再定点盲戳 `(1166,56)`；新增 `I_LOGIN_CG_SKIP`、用户中心 X `C_LOGIN_USER_CENTER_CLOSE` |
| `YYS-update-confirm-patch` | 客户端强制更新弹窗最多点 3 次「确定」（同一控件点 10 次会被判连点），下载超时 600s；`I_UPDATE_CONFIRM` |
| （无标记） | 资源下载完成后重启一次客户端；`tasks/Restart/login/` 4 张新模板 |

## 6. 其它任务线

| 任务 | 改动 |
|---|---|
| `WantedQuests`(+22) | 神秘妖怪地点未解锁时详情面板没有「追踪/前往」，连点到实例崩：命中 5 次后退回列表、跳过该行找下一个 |
| `Delegation`(+28) | 特殊委派（弥助的画等）剧情期间 `<<` 灯笼被 `REWARDS_CHAT` 命中（实测 0.98）→ 连点 10 次打死任务；返回键加连点上限，超限改点对白推进剧情 + 硬超时兜底 |
| `AreaBoss`(+19) | 地域鬼王只在 06:00-24:00 开启，其余时段跳过并排到当天 06:00（`check_time_window()`） |
| `Exploration/solo.py` | 组队页签判定走 `_tab_selected()`（同 §4 的 +2px 外扩问题），`appear_then_click` 前先确认 OFF 模板真的在 |
| `SixRealms`(+28) | 月之海选岛自愈重读 + 宁息岛兜底；`gate1` 新增 `I_BOSS_SHUTU2`、`I_BOSS_BATTLE_GIVEUP`（不打宝箱 / 放弃战斗） |
| `Hyakkiyakou`(+25) | 离屏 track 在热力图无匹配时忽略；Linux 设备降级 |
| `WeeklyTrifles`(+11) | `I_WT_SHARE_PROGRESS`：每周琐事分享进度识别 |
| `GeneralBattle`(+20) | 「锁定阵容」时的布阵准备：超时 5s→20s、8s 后补点高亮、失败留痕（`YYS-wq-prepare-patch`） |

## 7. 刻意保留的上游旧版（唯一的「落后」项）

`tasks/Component/GeneralInvite/gi/gi_flag_1_on.png` —— 本地是 62×21 带结构模板，
上游 `fe65e54b` 已重截成 56×15 纯奶油块。

**不要跟上游走**：纯色块 std≈1，`TM_CCOEFF_NORMED` 实测只有 0.365 < 0.8，
配合 `appear()` 会让页签判定再次死循环。本地走「带结构模板 + 模板匹配」，
上游走「纯色块 + 均值色」，两者不能混搭（`tests/test_general_invite_friend_tab.py` 锁住了这条）。

## 8. 回归测试套件（9 个，全部是本地新增）

| 套件 | 覆盖 |
|---|---|
| `test_general_invite_friend_tab.py` | 好友/最近页签判定、+2px 外扩陷阱、模板结构不变量 |
| `test_soul_drop_event_popup.py` | 时运加成弹窗（含真实事故帧 + 200 张负样本） |
| `test_restart_cg_skip.py` | CG 跳过 v2 / Restart 存活 |
| `test_login_badge.py` | 8+ / 16+ 适龄提示徽章 |
| `test_screen_asleep.py` | 息屏唤醒、纯黑帧判定 |
| `test_scheduler_survive.py` | 空闲等待认 pending、Restart 连败不杀进程 |
| `test_script_supervisor.py` | 子进程守护 / 退避 / 通知节流 |
| `test_orochi_member_timeout.py` | 队员等队长 90s 软跳过 |
| `test_meta_demon_star_select.py`、`tests/tasks/MetaDemon/test_share_config.py` | 逐星多选、分享配置解析、旧配置迁移 |

> 跑法：宿主没有 cv2/pytest，用容器跑
> `docker exec oas bash -lc 'cd /app/OnmyojiAutoScript && PYTHONPATH=. python3 tests/test_xxx.py'`
> （`PYTHONPATH=.` 不能省，部分套件在模块级 import `module.*`）

## 9. 风险 / 待办

1. **shallow clone 是隐患**：现在没法算 ahead/behind，也没法按 commit 追责。
   建议下次同步前 `git fetch --unshallow`（或重新 `git clone --recursive`），
   之后才能维护「local patch 台账」和精确的 `git diff upstream/master...local-patches`。
2. **上游已修、本地自己重写的点**（下次 `scripts/sync-upstream.sh` 会冲突，需人工确认）：
   - `GeneralInvite` 页签判定（上游 `3a454183` 换成模板匹配，本地是自有实现 + 还原的 roi）
   - `Exploration` 重写（上游 `3a454183` 把组队流程重写了，本地 `solo.py` 是另一套）
3. `tests/test_switch_onmyoji.py` 依赖 pytest，容器里没装（历史遗留，不影响其它套件）。
4. `config/LEVEL.json.bak-*`、`config/normal.json.bak-*` 是手工备份，未纳入版本管理。
