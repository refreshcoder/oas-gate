# 对接自部署的 OAS

本文说明如何把 OAS Cockpit 接到**你自己的 OAS 实例**上。

Cockpit 与 OAS 之间只有**三个接触点**，理解这三点就理解全部：

```
┌─────────────┐   ① 读文件    ┌──────────────┐
│    OAS      │ ───────────▶ │    gateway   │ ──▶ ② 写配置 / ③ 启停进程
│ (Python3.10)│  log/*.ndjson │              │
└─────────────┘               └──────────────┘
       ▲                              │
       └──────── oas-tap（注入）───────┘
```

| 接触点 | 方向 | 说明 |
|---|---|---|
| ① 事件文件 | OAS → gateway | tap 把事件写 `<OAS>/log/events/<账号>/*.ndjson` |
| ② 配置写入 | gateway → OAS | 调 OAS 自己的 `PUT /api/script/.../value`（热加载） |
| ③ 进程启停 | gateway → OAS | 用 `oracle_runner.py` 起指定账号的 `script.py` 等价进程 |

**关键前提：OAS 必须能由 gateway 启动/停止进程**，所以 gateway 需要能执行 OAS 的 Python。
如果你的 OAS 是别人已经在跑的、不让 gateway 碰，那就只能做「只读」接入（见文末）。

---

## 一、准备 tap（必须）

tap 是**零侵入**的：不需要改 OAS 任何文件，只通过 `PYTHONPATH` 注入。

```bash
# 确认 tap 能工作
cd oas-cockpit/oas-tap
python3 tests/test_parsers.py     # 应全过
```

它由 `sitecustomize.py` 生效，所以运行 OAS 时只要设置两个环境变量：

```bash
export PYTHONPATH=/path/to/oas-cockpit/oas-tap:$PYTHONPATH
export OAS_TAP=1
export OAS_ACCOUNT=<账号名>          # 事件会写进 log/events/<账号名>/
```

⚠️ `OAS_ACCOUNT` 必须与你要跑的**真实账号名**一致（OAS 的 `config/<账号>.json` 文件名）。
runner 脚本会自动处理这一点。

---

## 二、场景 A：OAS 跑在 Docker（推荐）

OAS 要求 Python 3.10，很多机器的系统 Python 是 3.11+。用 Docker 最省事。

### 1. 构建镜像

```bash
./scripts/oas-docker.sh build
```

如果你想用自己的 OAS（不是本仓库的 submodule），改 `scripts/oas-docker.sh` 顶部的：

```bash
OAS_DIR="$ROOT/vendor/oas"        # ← 改成你的 OAS 目录
```

### 2. 启动一个账号

```bash
./scripts/oas-docker.sh run 你的账号名
```

它等价于：

```bash
docker run --rm -it \
  --user "$(id -u):$(id -g)" \
  --network host \
  -e HOME=/tmp -e TZ=Asia/Shanghai \
  -v "$OAS_DIR:/app/OnmyojiAutoScript:rw" \
  -v "$TAP_DIR:/opt/oas-tap:ro" \
  -v "$ROOT/gateway/engine/oas_runner.py:/opt/oas_runner.py:ro" \
  -e PYTHONPATH=/opt/oas-tap -e OAS_ACCOUNT=你的账号名 -e OAS_TAP=1 \
  -w /app/OnmyojiAutoScript \
  oas-cockpit/oas:3.10 \
  python3 /opt/oas_runner.py 你的账号名
```

两个容易踩的点：

- **`--user $(id -u):$(id -g)`**：不加的话容器以 root 写文件，会在宿主
  `vendor/oas` 留下 root 拥有的 `log/`、`__pycache__`，之后 `git`/`rm` 全部
  `Permission denied`。
- **`oas_runner.py` 而不是 `script.py`**：`script.py` 的 `__main__` 写死了
  `Script("oas1")`，命令行传的账号名会被**静默忽略**——事件会挂到错误账号下。

### 3. 启动 gateway

```bash
cd gateway
export OAS_ROOT=/绝对路径/oas-cockpit/vendor/oas
export OAS_EVENT_ROOT=$OAS_ROOT/log/events
export OAS_SERVER_URL=http://127.0.0.1:22267   # 可选，见下方「热加载」
.venv/bin/python main.py
```

### 4. 启动前端

```bash
cd web && npm run dev      # http://localhost:3999
```

---

## 三、场景 B：OAS 跑在宿主机

前提：宿主有 Python 3.10 环境（conda / pyenv / venv 都行）。

```bash
# 用能跑 OAS 的那个解释器
export OAS_ROOT=/你的/OAS/目录
cd gateway
export OAS_ROOT=$OAS_ROOT
export OAS_EVENT_ROOT=$OAS_ROOT/log/events
.venv/bin/python main.py
```

gateway 默认用 `python3` 启动 OAS 进程。**如果它不是 3.10**，必须指定：

```bash
export OAS_PYTHON=/opt/conda/envs/oas/bin/python   # 或用 pyenv 的路径
```

验证解释器对不对：

```bash
$OAS_PYTHON -c "import rich, cv2"   # 不报错才行
```

---

## 四、三个接触点的细节

### ① 事件文件：`OAS_EVENT_ROOT`

tap 按「账号 / 日期 / pid」分文件写：

```
$OAS_ROOT/log/events/
└── 你的账号名/
    ├── 2026-11-26.12345.ndjson
    ├── 2026-11-26.12346.ndjson
    └── seq                       # 跨进程共享的序号
```

gateway 用 `tail` 读它，**按文件偏移去重**（不用全局 seq，因为多进程各写各的）。
所以 `OAS_EVENT_ROOT` 必须是宿主机可读的路径——Docker 场景下靠挂载实现。

### ② 配置写入：`OAS_SERVER_URL`

不设这个变量时，gateway 改配置是**直接写 `config/*.json`**：OAS 跑着的进程
感知不到，要重启才生效。

设了之后走 OAS 自己的接口，它会 `save()` 并触发重载：

```bash
export OAS_SERVER_URL=http://127.0.0.1:22267   # OAS 的 WebUI 端口
```

端口在你的 `config/deploy.yaml` 的 `WebuiPort` 里。它是 **OAS 自己的服务**，
不是 gateway——需要你另外把 OAS 的 WebUI 起起来。

⚠️ **OAS 跑在 macvlan 容器里时，宿主 ping 不通它的局域网地址**（实测 100% 丢包），
所以 `OAS_SERVER_URL` 不能填 `192.168.x.x`。给容器额外挂一条内部桥（见
`scripts/gateway.sh` 里的注释），填桥地址（如 `http://172.31.99.2:22267`）。

连不上 OAS（端口不通/服务没起）时会降级回写文件，返回里标明 `hotloaded: false`，
前端 toast 提示「引擎未连接，需重启后生效」。

OAS **在线但明确拒绝**某个 key（返回 `false` / 4xx，通常是 schema key 与 OAS 的
配置命名对不上）时**不降级**，直接 422 `HOTLOAD_REJECTED`：写文件只是把
`Alas.Emulator.Serial` 当嵌套路径塞进 `config/*.json`，OAS 根本不读，等于往
配置里写垃圾。

### ③ 进程启停

`ProcManager` 用 `subprocess` 起 `oas_runner.py`，所以**要求 gateway 与 OAS
在同一台机器的同一个 Python 环境里**。

- **场景 B（宿主机 OAS）**：配好 `OAS_PYTHON` 就能用，启停按钮真正生效。
- **场景 A（Docker OAS）**：**这条路走不通**。gateway 在宿主机，宿主
  `python3` 跑不了 OAS，点「开始」会立刻返回
  `action.result {ok:false, reason:"进程启动后退出（code 1）"}`。
  `scripts/oas-docker.sh run` 是**手动**起账号，界面按钮只能改状态。

要让 Docker 场景的启停也生效，需要把 `ProcManager` 从 `subprocess` 改成
`docker run`（或让 gateway 也进同一个容器）。这是当前实现的真实限制。

---

## 五、只读接入（如果不想让 gateway 碰任何东西）

如果 OAS 是别人在维护、你只想看不想改：

```bash
cd gateway
export OAS_ROOT=/你的/OAS
export OAS_EVENT_ROOT=$OAS_ROOT/log/events
export OAS_MOCK=0
.venv/bin/python main.py
```

**不要设 `OAS_SERVER_URL`**，也不要点界面上的「开始/暂停/改配置」。
事件流、时间轴、历史、日志都是只读的，完全够用。

要让老事件也进来，OAS 需要在启动时带上 tap（`PYTHONPATH` + `OAS_ACCOUNT`）。
已经跑起来的 OAS 进程**不会**因为事后设置环境变量而开始埋点。

---

## 六、验证清单

接好之后依次确认：

```bash
# 1. gateway 起来了
curl -s localhost:8765/api/accounts | head -c 200

# 2. 发现了你的账号（从 OAS 的 config/*.json 自动扫）
curl -s localhost:8765/api/accounts | python3 -c "import json,sys;print([a['id'] for a in json.load(sys.stdin)])"

# 3. 事件在流动（跑一次任务后）
ls -la $OAS_ROOT/log/events/*/

# 4. 配置 schema 可读（字段/当前值/中文标签都来自 OAS 活模型）
curl -s localhost:8765/api/accounts/<账号>/schema | head -c 200

# 5. 热加载通不通（设了 OAS_SERVER_URL 才有意义）
curl -s -X PUT -H 'Content-Type: application/json' \
  -d '{"values":{},"base_rev":""}' localhost:8765/api/accounts/<账号>/config
```

前端打开 `#/a/<账号>/overview`，顶部应显示「事件流已连接」，不应有「与引擎断开」。

---

## 七、常见问题

| 现象 | 原因 | 处理 |
|---|---|---|
| 账号列表为空 | `config/*.json` 没有你的账号 | 先用 OAS 自己建一个配置 |
| 事件不来 | OAS 启动时没带 `PYTHONPATH`/`OAS_TAP` | 参考第一节重新起 OAS 进程 |
| `log/error` 里的截图路径对不上 | 容器内 `/app/OnmyojiAutoScript` 映射到宿主 | 设 `OAS_CONTAINER_ROOT` |
| 改配置要重启才生效 | 没设 `OAS_SERVER_URL` | 见第四节 ② |
| 宿主的 `vendor/oas` 报权限错 | 容器以 root 跑过 | `scripts/oas-docker.sh` 已加 `--user`；历史的用 `docker run --rm -v ... alpine chown` 修 |
| 界面「开始」不真起进程 | 见第四节 ③ | 当前限制 |


---

## 八、能力探测与按钮隐藏

Cockpit 不再「全部按钮都渲染、点了才失败」。gateway 启动时**真实探测**本机能力，
前端按能力隐藏按钮。

### 探测项

| 能力 | 判定方式 | 不可用时隐藏 |
|---|---|---|
| `process` | 用 `OAS_PYTHON` 起子进程试 import `rich`/`cv2`/`pydantic` | 开始/暂停/全部开始/重连/跳过 |
| `config_write` | `OAS_ROOT/config` 目录可写 | 配置页保存按钮（改为「只读」） |
| `config_hotload` | `OAS_SERVER_URL` 连通 | 不隐藏，但提示「未接热加载，需手动重启引擎」 |
| `screenshot` | 有 `OAS_ROOT`（能映射路径） | 看截图 |
| `accounts_create` | config 目录可写 | 向导的「开始」 |

`process` 的判定**不只看版本号**——即使 `python3 --version` 是 3.10，没装依赖
一样跑不起来。所以直接起一个子进程试 import。

### 查看探测结果

```bash
curl -s localhost:8765/api/env | python3 -m json.tool
```

```json
{
  "capabilities": ["config_write", "screenshot", "accounts_create"],
  "checks": {
    "process": {"ok": false, "reason": "python3 缺少 OAS 依赖：rich,cv2,pydantic（pip install -r requirements.txt）"},
    "config_hotload": {"ok": false, "reason": "未设置 OAS_SERVER_URL（改配置需重启生效）"}
  }
}
```

没看到 `process` 就说明：这台机器上**界面不会有启停按钮**——这是对的，
因为确实点不动。要恢复，配好 `OAS_PYTHON`：

```bash
export OAS_PYTHON=/opt/conda/envs/oas/bin/python
$OAS_PYTHON -c "import rich, cv2"     # 不报错才行
```

重启 gateway 后 `capabilities` 里应出现 `process`。

### 两种环境的实测对比

同一个探测函数：

| 目标解释器 | 结果 |
|---|---|
| 宿主 `python3`（3.13，无 OAS 依赖） | ✗ `缺少 OAS 依赖：rich,cv2,pydantic` |
| `docker run ... python3`（OAS 镜像） | ✓ `OK` |

### 刷新

探测结果缓存到进程结束。改了环境变量后需重启 gateway，
或 `curl -X POST localhost:8765/api/env?refresh=1`。


---

## 九、上游同步

OAS 依赖的是自维护 fork。分支结构刻意做成「镜像 + 定制」两层：

```
upstream(nearaura)/master  ──▶  refreshcoder/master     纯净镜像，只快进
                                        │
                                        └──▶ local-patches   自维护定制
```

**为什么 master 只允许快进**：它必须永远是上游的精确副本，这样

- 上游更新零冲突（`--ff-only` 必定成功）
- `git diff master local-patches` 精确展示"我改了什么"
- 随时可丢弃定制、退回纯净上游

### 一条命令同步

```bash
./scripts/sync-upstream.sh --check   # 只看有没有更新，不改任何东西
./scripts/sync-upstream.sh           # 同步但不推送
./scripts/sync-upstream.sh --push    # 同步并推送两个分支
```

脚本做的事：

1. 干净性检查（只放行 `config/template.json` 这个运行时必改文件，切分支前先还原）
2. `git fetch upstream`
3. `master` **`--ff-only`** 到上游；有本地独有提交则中止
4. 把 `master` 合进 `local-patches`
5. **校验 tap 依赖的日志锚点**（见下）
6. 跑解析器测试
7. 可选：推送 + 更新 `scripts/oas-version.txt`

**任何一步失败都立即停止，不会推送半成品。**

### 锚点校验（最重要的一环）

tap 靠固定日志文本识别事件。上游如果改了格式，**合并能成功但 tap 会静默失效** ——
界面不再显示任务进度，且不报错。所以每次同步都强制校验：

| 检查 | 位置 |
|---|---|
| `Scheduler: Start task` / `End task` | `script.py` |
| `Request human takeover` | `script.py` |
| `保存详细错误的日志和截图到路径` | `script.py` |
| `func(config, state_queue, log_pipe_in)` 签名 | `module/server/script_process.py` |

任一缺失 → 中止并提示改 `oas-tap/oas_tap/parsers/logs.py` 的正则。

### 冲突处理原则

上游与本地常出现「双方各修了同一个问题」。实测两次：

| 文件 | 本地 | 上游 | 解法 |
|---|---|---|---|
| `tasks/Restart/assets.py` | `I_LOGIN_8_16` | `I_LOGIN_16` | 两个模板都保留 |
| `tasks/Restart/login.py` | 认 `8_16` | 认 `16` | 三个都认 |

**默认取向：两个都保留**，除非确认上游版本完全覆盖本地场景。

### 自动化（可选）

**推荐：宿主侧 systemd timer**，一条流水线做完「合并 → 校验 → 部署 → 回滚 → 通知」：

```bash
sudo cp deploy/systemd/oas-daily-sync.* /etc/systemd/system/
sudo systemctl enable --now oas-daily-sync.timer
```

完整说明（配置项、冲突处理、失败语义）见 [`DAILY-SYNC.md`](DAILY-SYNC.md)。

只想要「合并 + 推送」、部署另走 CI 的话，也可以加一个 GitHub Actions 定时任务跑
`./scripts/sync-upstream.sh --push`。建议先手动跑几次、确认锚点校验没误报再上 CI。

### 同步脚本的自测

```bash
./scripts/tests-sync-upstream.sh    # 11 项防护断言（不联网、不改仓库）
```


---

## 十、CI

`.github/workflows/ci.yml` 四个并行 job，总共约 5 分钟：

| job | 环境 | 内容 |
|---|---|---|
| `gateway` | Python 3.13 | 自动发现所有 `tests_*.py` + submodule 指针校验 |
| `tap` | Python 3.10 / 3.13 矩阵 | 解析器测试（纯 stdlib，确保不用新语法） |
| `web` | Node 20 | `npm ci` + 9 组逻辑测试 + `vite build` |
| `scripts` | — | 仓库防护脚本自检 |

本地与 CI 跑**同一条命令**，避免「我这儿能过」：

```bash
./scripts/test-all.sh           # 全部
./scripts/test-all.sh gateway   # 单个 job
```

### 关于 submodule 凭据

`vendor/oas` 指向 `refreshcoder/OnmyojiAutoScript`，它**是公开仓库**，
匿名 HTTPS 即可检出，**不需要配 PAT**。

如果将来把它改成私有，CI 的 checkout 步骤会失败并打印提示，届时需要：
1. 建一个带 `repo` 权限的 Personal Access Token
2. 加到仓库 Secrets，名字任意（如 `SUBMODULE_PAT`）
3. 在 checkout 前把 HTTPS 改写成带 token 的形式：

```bash
git config --global url."https://x-access-token:${TOKEN}@github.com/".insteadOf "https://github.com/"
```

### nightly 冒烟

`nightly-smoke.yml` 用真实 OAS 容器验证 tap 能产出事件。
**定时触发已关闭**（私有仓库 Actions 分钟数有限额，而它要构建 1.14GB 镜像），
只保留 `workflow_dispatch` —— 需要时在 Actions 页面手动 Run workflow。

### 本地模拟 CI

想在不推送的情况下验证 CI 会不会过：

```bash
git clone --recursive <repo> /tmp/ci_sim
cd /tmp/ci_sim && python3 -m venv gateway/.venv \
  && gateway/.venv/bin/pip install -q -r gateway/requirements.txt \
  && ./scripts/test-all.sh gateway
cd web && npm ci && cd .. && ./scripts/test-all.sh web
```

---

## 十一之前：时区必须与 OAS 一致

OAS 的调度数据（`next_run`）是**不带时区的本地时间字符串**，由 OAS 进程
所在环境决定。gateway 只做格式化，无法推断时区。

所以宿主与容器的时区必须一致，否则时间轴会整体偏移（常见表现：
差 8 小时，或跨零点后日期差一天）：

```bash
# 容器
docker run -e TZ=Asia/Shanghai ...
# 宿主（gateway 所在机器）
export TZ=Asia/Shanghai
```

排查：`date` 与 `gateway/.venv/bin/python -c "from datetime import datetime;print(datetime.now())"`
应给出同一个本地时间。

---

## 十一、事件留存与磁盘上限

### 问题

`TASKS.md` 风险表承诺「NDJSON 按天分文件 **+ 14 天清理**」。
前半段 tap 一直做了（`emitter._rotate` 按天 + 按进程轮转），
**后半段直到 2026-11-30 都没实现** —— 长期挂着只会单向增长：

- `vendor/oas/log/events/<acc>/<date>.<pid>.ndjson`（tap 写的权威事件）
- `gateway/engine/events/<acc>/<date>.ndjson`（gateway 的镜像，之前是无限追加的 `events.ndjson`）
- `gateway/engine/cockpit.db` 的 `events` 表

### 实现

`gateway/engine/retention.py`，`startup()` 里起一个后台任务：**启动时跑一次，之后每 6 小时一次**。

```bash
OAS_RETENTION_DAYS=30 ./scripts/dev.sh    # 默认 30，可改
```

| 项 | 值 |
|---|---|
| 默认保留 | **30 天**（`OAS_RETENTION_DAYS`） |
| 清理周期 | 6 小时 |
| 清理对象 | 三处：`OAS_EVENT_ROOT`、gateway 镜像目录、DB `events` 表 |
| DB 判断 | `substr(ts,1,10) < cutoff`（兼容 `Z` 与 `+08:00`） |
| 文件判断 | **mtime**，不解析文件名 |
| 日志 | 只在真的删了东西时打 `[retention] 清理完成 {...}` |

### 为什么是 30 天而不是承诺的 14 天

`engine/attribution.py` 的 `LOOKBACK_DAYS = 30` —— 处方第 4 个动作
「上次「继续」修好了（4/4 次）」看 30 天历史。14 天清理会**静默缩短归因窗口**：
用户只会觉得「归因按钮怎么不出现了」，却查不出原因。

宁可多留 16 天，也不让功能悄悄退化。`tests_retention.py` 里有一条断言
`DEFAULT_RETENTION_DAYS >= attribution.LOOKBACK_DAYS` 守住这个关系。
真要调小，请同时改归因窗口。

### 四条安全约束（每条都有测试）

1. **只删 `*.ndjson`**。`emitter` 的 seq 计数器在 `<acc>/seq`，
   删了会让 seq 从 0 重来，与 `PRIMARY KEY(acc,seq)` 撞车并**静默覆盖历史**。
   `.seq.lock` 同理。
2. **按 mtime 判断**，不信文件名里的日期（文件名可能被手工改）。
3. **每个账号至少保留最新的一个文件**，避免把 seq 推断的来源清空
   （`emitter._scan_max_seq` 在 seq 文件丢失时会扫目录）。
4. SQLite 删行不立刻缩文件，但页会被后续写入复用 —— 这就是「有上限」，
   **不做 VACUUM**（会锁全库，代价太大）。

### SQLite WAL

`store.init_db()` 设 `PRAGMA journal_mode=WAL`（数据库文件级持久设置，一次即可）。
好处：tail 写 `events` 时，历史页 / 归因 / 快照的读不会被写锁阻塞。
`synchronous` 保持默认 `FULL`，不为性能牺牲掉电 durability —— 事件本来还有 NDJSON 兜底。

### 手工清理 / 验证

```bash
# 看当前 journal 模式
./gateway/.venv/bin/python -c "
import sqlite3; print(sqlite3.connect('gateway/engine/cockpit.db').execute('PRAGMA journal_mode').fetchone()[0])"
# → wal

# 只跑留存测试
cd gateway && .venv/bin/python tests_retention.py    # 13 项
```
