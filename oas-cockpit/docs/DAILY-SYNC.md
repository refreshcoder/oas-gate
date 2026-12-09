# 每日自动同步上游 OAS

> 目标：每天把上游 `nearaura/OnmyojiAutoScript` 的改动合进 `local-patches`，
> 验证通过后自动部署；任何一步不放心就回滚并通知，绝不让半成品跑在线上。

---

## 0. 先说结论

**能做，但不要「在容器里 `git pull` + 自动 merge」**。原因很具体：

- `local-patches` 是**改写式**补丁：74 个文件有差异、47 个是直接改上游文件
  （见 `LOCAL-PATCHES.md`），和上游的改动区域天然重叠；
- 实测把当前上游 `master`（19 个提交）合进来，直接冲突 4 个文件：
  `module/atom/image.py`、`module/device/device.py`、
  `tasks/Component/GeneralInvite/general_invite.py`、`tasks/Orochi/script_task.py`；
- 这类冲突的正确解法是「两个都保留」的语义判断，机器替不了。

所以这套自动化保证的是**节奏**，不是「永远不需要人」：

| 情况 | 自动做什么 |
|---|---|
| 上游改动没碰到本地补丁 | 合并 → 校验 → 部署 → 推送 → 通知「完成」 |
| 合并冲突 | **中止、回滚、保留旧版本**，通知冲突文件清单 → 人来解决 |
| 锚点/解析器校验失败（上游改了日志格式） | 同上回滚 + 通知，避免 tap 静默失效 |
| 部署后 gateway 起不来 | 回滚 commit、重启回旧版本、通知 |
| 有账号一直在跑 | 等到空闲窗口（默认最多 30 分钟），等不到就跳过并通知 |

真正要做到「零人工」，得先把补丁收敛成「新增模块 + 极薄 hook」的形式
（见 §7）。在那之前，这套脚本的价值是：**每天自动把能合的合掉、把不能合的
第一时间报给你**，而不是攒一个月再一次性爆炸。

---

## 1. 流水线

```
systemd timer 05:20（Asia/Shanghai）
  └─ daily-sync.sh
       ├─ flock 互斥
       ├─ 预检：仓库干净 / submodule 已检出 / git 身份存在
       ├─ 空闲确认：GET /api/accounts，有 RUNNING 就等（默认最多 30 分钟）
       ├─ sync-upstream.sh
       │    ├─ fetch upstream master
       │    ├─ master --ff-only（纯净镜像）
       │    ├─ master 合入 local-patches ──冲突──▶ abort + 回滚 + 通知
       │    ├─ tap 锚点校验（4 处日志文本 + runner 函数签名）
       │    └─ oas-tap 解析器测试
       ├─ 可选：./scripts/test-all.sh gateway
       ├─ 部署：重启 oas-* 容器 → 执行 GATEWAY_RESTART_CMD → 健康检查
       │        失败 ──▶ reset 回滚 + 重启旧版本 + 通知
       ├─ 推送：fork master/local-patches → 更新 oas-version.txt
       │        → 提交 submodule 指针 → push
       └─ 通知（Server 酱 / webhook）
```

`05:20` 是刻意选的：在 `07:05 Restart` 任务和 `08:00` 早间任务之前，
而且脚本自己还会再确认一次所有账号都空闲，**不会在跑到一半时换代码**。

---

## 2. 安装

前提：仓库已经在宿主机某个用户下跑起来（`gateway` 能访问 `:8765`，
`oas-*` 容器由该用户用 docker 管理）。

```bash
cd /root/oas-gate          # 换成你的实际路径

# 1) 配置
sudo mkdir -p /etc/oas-gate
sudo cp scripts/daily-sync.env.example /etc/oas-gate/daily-sync.env
sudo chmod 600 /etc/oas-gate/daily-sync.env
sudo editor /etc/oas-gate/daily-sync.env     # 至少填 GATEWAY_RESTART_CMD、NOTIFY_URL

# 2) systemd 单元（默认 User=root，仓库属于别的用户就改 User/WorkingDirectory）
sudo cp deploy/systemd/oas-daily-sync.* /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now oas-daily-sync.timer

# 3) 先手工演练一次（只合并，不部署、不推送）
DEPLOY_MODE=off PUSH=0 ./scripts/daily-sync.sh --force
```

确认无误后，把 `DEPLOY_MODE` 改回 `docker`、`PUSH=1` 即可。

---

## 3. 配置

配置文件默认 `/etc/oas-gate/daily-sync.env`（可用 `OAS_SYNC_CONFIG` 覆盖），
完整注释见 `scripts/daily-sync.env.example`。最常改的：

| 变量 | 默认 | 说明 |
|---|---|---|
| `GATEWAY_URL` | `http://127.0.0.1:8765` | 判断空闲 + 健康检查 |
| `DEPLOY_MODE` | `docker` | `docker` / `custom` / `off` |
| `OAS_CONTAINER_PREFIX` | `oas-` | 要重启的容器名前缀（`oas-LEVEL`、`oas-MAVEL`…） |
| `GATEWAY_RESTART_CMD` | 空 | 例：`systemctl restart oas-gateway`；留空则只重启 OAS 容器并在日志里警告 |
| `PUSH` | `1` | 部署成功后才推送 |
| `WAIT_IDLE_SECONDS` | `1800` | 等空闲窗口的上限 |
| `NOTIFY_URL` | 空 | Server 酱：`https://sctapi.ftqq.com/<SendKey>.send` |
| `NOTIFY_ON` | `conflict,failure` | 想每天收到成功摘要就加 `success` |

> `GATEWAY_RESTART_CMD` 怎么填，取决于你现在怎么起 gateway：
> `systemctl restart oas-gateway`、`tmux send-keys -t oas C-c`、
> 或 `supervisorctl restart oas-gateway` 都行 —— 脚本只负责执行它。

---

## 4. 遇到冲突怎么处理

通知里会带冲突文件清单。处理步骤（在宿主机、仓库根目录）：

```bash
cd /root/oas-gate

# 1) 先确认线上没受影响（脚本已回滚）
git -C vendor/oas log --oneline -1

# 2) 重新触发一次合并，让它停在冲突状态
./scripts/sync-upstream.sh

# 3) 解决冲突（原则：双方各修同一问题时，两个都保留）
git -C vendor/oas status
#   ... 编辑 ...
git -C vendor/oas add -A
git -C vendor/oas commit

# 4) 让自动化接管：部署 + 推送（--force 跳过空闲等待只在你确认账号空闲时用）
./scripts/daily-sync.sh --force
```

第 4 步里 `daily-sync.sh` 会把「已合并但没部署」的状态识别出来
（靠 `.git/oas-deployed-sha` 标记），所以人工合并的提交不会漏部署。

---

## 5. 观察与排障

```bash
systemctl list-timers oas-daily-sync.timer
journalctl -u oas-daily-sync -n 100 --no-pager
tail -f log/daily-sync.log
cat .git/oas-deployed-sha          # 线上正在跑的 OAS commit
git -C vendor/oas log --oneline -5 # 本地分支状态
```

常见情况：

| 日志 | 含义 | 处理 |
|---|---|---|
| `上游无更新` | 今天没有新提交 | 正常，不重启、不通知（除非 `NOTIFY_ON` 含 success） |
| `合并冲突，已中止并回滚` | 需要人工合并 | 见 §4 |
| `锚点校验失败` | 上游改了日志格式，tap 会静默失效 | 改 `oas-tap/oas_tap/parsers/logs.py` 正则后重跑 |
| `gateway 不可达` | 无法确认空闲 | 检查 8765；脚本会跳过而不是硬来 |
| `部署失败已回滚` | 新版本起不来 | 看 journal；旧版本已恢复 |

---

## 6. 测试

```bash
./scripts/tests-daily-sync.sh   # 28 项离线断言：语法、配置、顺序，以及三条真实路径
./scripts/test-all.sh scripts   # 连同其它仓库防护脚本一起跑
```

`tests-daily-sync.sh` 用本地 bare 仓库伪造 upstream/fork，验证：

1. 干净合并（上游新增文件 + 本地补丁共存）；
2. 冲突时 HEAD / master / 工作区全部回到同步前；
3. 合并成功但锚点被改坏时同样回滚（最容易漏的一条）。

---

## 7. 要真正做到「零人工」，还差什么

当前 `local-patches` 是**改写上游文件**，冲突是结构性的。下一步（按收益排序）：

1. **补丁收敛**：把 47 个「改上游文件」的地方改成
   `local_patches/` 包 + 极薄 hook（1 行 import / 工厂覆盖），
   让上游改这些文件时不再撞车。`LOCAL-PATCHES.md` 里的 `YYS-*` 标记
   就是重构清单。
2. **冲突记忆**：在 `vendor/oas` 打开 `git rerere`，
   同类冲突（如 Restart 的 8/16 徽章、GeneralInvite 页签）人工解一次后自动复用。
3. **跟踪 dev 轨**：现在跟 `master`（上游周日/周三自动合并 dev→master），
   节奏慢但稳；如果某个 bug 等不及，可以临时手动 `UPSTREAM_BRANCH=dev` 同步一次。
4. **失败升级**：连续 N 天冲突未处理时，把提醒从 Server 酱升级到更醒目的渠道。
