# 原生 OAS 部署（Linux / Windows）

> 适用：OAS 不用 Docker，直接跑在宿主机（Python 3.10）。
> gateway 仍然用宿主机 Python（3.11+），通过 OAS HTTP + 事件文件对接。
> Docker OAS 的安装见 [install.md](install.md)。

## 0. 两种子场景

| 场景 | OAS | gateway | 说明 |
|---|---|---|---|
| 2 | Linux 原生 | Linux 原生 | 最常见；Python 3.10 venv 跑 OAS |
| 3 | Windows 原生 | Windows 原生 | OAS 官方主场景；gateway 用 PowerShell 启动 |

共同点：

- OAS 必须开 HTTP API（默认 `:22267`）；
- tap 通过 `PYTHONPATH` 注入，事件写 `<OAS_ROOT>/log/events/<账号>/`；
- gateway 的 `OAS_PROC_MODE` **不要设**（外部模式），起停账号走 OAS 的 `/{acc}/start|stop`；
- 原生模式下没有 `oas` 容器，服务页的「重启容器/更新并重启」不可用，见第 6 节。

## 1. Linux 原生 OAS

### 1.1 准备 OAS（Python 3.10）

```bash
cd /opt/OnmyojiAutoScript
python3.10 -m venv .venv
. .venv/bin/activate
pip install -r requirements.txt
```

如果系统没有 3.10，用 pyenv/conda 装一个；**不要**用 3.11+ 跑 OAS（依赖不兼容）。

### 1.2 启动 OAS（带 tap）

```bash
export OAS_ROOT=/opt/OnmyojiAutoScript
export PYTHONPATH=/opt/oas-gate/oas-tap:$PYTHONPATH
export OAS_TAP=1
cd "$OAS_ROOT"
.venv/bin/python server.py --run LEVEL MAVEL
```

OAS 会在 `22267` 起 HTTP；账号名必须与 `config/<账号>.json` 一致。

### 1.3 启动 gateway

```bash
export OAS_ROOT=/opt/OnmyojiAutoScript
export OAS_EVENT_ROOT=$OAS_ROOT/log/events
export OAS_SERVER_URL=http://127.0.0.1:22267
# 不要设 OAS_PROC_MODE
cd /opt/oas-gate
gateway/.venv/bin/python gateway/agent_cli.py gateway start
```

或继续用 `./scripts/gateway.sh`（前台）。

### 1.4 验收

```bash
./scripts/doctor.sh --json     # mode 应为 native
./scripts/smoke.sh --json
```

`doctor` 的 `docker` 可以是 `null`（warning），`oas_container` 缺失不算错误；只要 `oas_server` 通、`event_root`/`db` 在，`status` 就是 `ok`。

## 2. Windows 原生 OAS

### 2.1 依赖

- OAS：Python **3.10**（官方支持 Windows）；
- gateway：Python **3.11+**；
- Node 18+（构建前端，或者直接用仓库里的 `web/dist`）；
- PowerShell 5+；不需要 Docker。

### 2.2 准备 OAS

```powershell
cd D:\OnmyojiAutoScript
py -3.10 -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

### 2.3 启动 OAS（带 tap）

```powershell
$env:OAS_ROOT = "D:\OnmyojiAutoScript"
$env:PYTHONPATH = "D:\oas-gate\oas-tap;" + $env:PYTHONPATH
$env:OAS_TAP = "1"
cd $env:OAS_ROOT
.\.venv\Scripts\python.exe server.py --run LEVEL MAVEL
```

> Windows 的 `PYTHONPATH` 用 **分号** 分隔；`sitecustomize.py` 同样生效。

### 2.4 启动 gateway

```powershell
cd D:\oas-gate
$env:OAS_ROOT = "D:\OnmyojiAutoScript"
$env:OAS_EVENT_ROOT = "$env:OAS_ROOT\log\events"
$env:OAS_SERVER_URL = "http://127.0.0.1:22267"
# 不要设 OAS_PROC_MODE
.\scripts\gateway.ps1 start
```

`gateway.ps1` 会用 `gateway\.venv\Scripts\python.exe`，日志写到 `log\gateway.log`，PID 写到 `gateway\.gateway.pid`。

停止 / 重启 / 状态：

```powershell
.\scripts\gateway.ps1 stop
.\scripts\gateway.ps1 restart
.\scripts\gateway.ps1 status
```

### 2.5 验收（PowerShell）

```powershell
.\scripts\doctor.ps1 --json
.\scripts\status.ps1 --json
.\scripts\smoke.ps1 --json
```

### 2.6 Git Bash / WSL 与 .ps1

- **Git Bash**：可以跑 `.sh`（仓库里的 wrapper 已同时识别 `.venv/Scripts/python.exe`），
  这时 `.ps1` 只是可选的便捷入口，不是必须；
- **WSL**：不要用它跑 Windows 原生 OAS。WSL 是独立的文件系统/网络/ADB 命名空间，
  `OAS_ROOT`、事件目录、`adb`、防火墙都和 Windows 原生不是一套；
- **PowerShell / cmd**：不装 bash 也能用，直接：

  ```powershell
  python gateway\agent_cli.py doctor --json
  python gateway\agent_cli.py gateway start
  ```

  `.ps1` 只是把这些命令包了一层，方便记忆。

### 2.7 Windows 注意

- 路径用反斜杠，`.sh` 不能用；用 `.ps1` 或 `python gateway\agent_cli.py ...`；
- 原生模式下 gateway 不管理 OAS 进程，OAS 由你自己（或任务计划）启动；
- ADB 必须在 PATH 里，OAS 才能连模拟器；
- 防火墙放行 gateway 8765（仅内网）。

## 3. 模式识别

gateway `/api/health` 会报告：

- `oas_mode: docker`：容器在跑；
- `oas_mode: native`：容器不在，但 OAS HTTP 通；
- `oas_mode: offline`：都不通。

`doctor/status` 同样输出 `mode`。

## 4. 账号启停

原生模式与 Docker 模式一致，gateway 调 OAS HTTP：

```bash
curl -X POST http://127.0.0.1:8765/api/accounts/LEVEL/runs
curl -X DELETE http://127.0.0.1:8765/api/accounts/LEVEL/runs/current
```

不会在宿主机再起第二个 OAS 进程。

## 5. 更新

### gateway

```bash
git pull --ff-only
gateway/.venv/bin/pip install -r gateway/requirements.txt   # Linux
gateway\.venv\Scripts\pip install -r gateway\requirements.txt  # Windows
python gateway/agent_cli.py gateway restart
```

### OAS（原生）

服务页的「更新并重启」依赖 docker，**原生模式不可用**。手工：

```bash
cd <OAS_ROOT>
git fetch origin local-patches
git merge --ff-only origin/local-patches
# 重启 OAS 进程（Ctrl-C 后重新 server.py --run ...）
```

当前 gateway 没有托管原生 OAS 的进程生命周期，重启 OAS 需要你自己做。

## 6. 原生模式的能力边界

| 能力 | Docker 模式 | 原生模式 |
|---|---|---|
| 账号 start/stop | ✅ OAS API | ✅ OAS API |
| 处方动作 retry/resume/reconnect | ✅ 重启脚本进程 | ✅ 重启脚本进程 |
| restart_game / restart_emulator | ❌ 无 API | ❌ 无 API |
| 重启 OAS 容器 | ✅ 服务页 | ❌（需手工重启进程） |
| OAS 代码更新 | ✅ 服务页（ff-only） | ❌（手工 git + 重启） |
| 学到的弹窗模板 | ✅ 动态加载 | ✅ 动态加载（重启 OAS 后生效） |

> 如果你希望原生模式也能在面板里重启/更新 OAS，需要给 gateway 增加“原生进程 supervisor”，目前没有做。
