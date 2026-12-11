# 从独立 oas 容器迁移到 oas-gate 单容器

> 目标：用 `oas-gate` 单容器替换正在运行的 `oas` 容器，同时保留：
> OAS 代码目录、`.git`、`local-patches` 本地补丁、`config/`、`log/events`、ADB 凭据。
>
> 迁移脚本：`deploy/single-container/migrate.sh`
> 单容器 compose：`deploy/single-container/docker-compose.yml`

## 原则

1. **OAS 目录不搬家**：始终 bind mount
   `/mnt/user/appdata/yys-unraid-redroid/OnmyojiAutoScript`；
2. **旧容器只 stop，不 down/不删除**，保留回滚；
3. **不执行** `git reset --hard`、`git clean`、`git pull`、版本切换；
4. 先备份，再停旧 gateway，最后才启动新容器；
5. `cutover` / `rollback` 必须显式 `--yes`。

## 常用命令

```bash
cd /root/oas-gate

./deploy/single-container/migrate.sh preflight   # 只读检查
./deploy/single-container/migrate.sh backup      # git bundle/tag/config/ADB/DB
./deploy/single-container/migrate.sh runtime     # 挂载目录与数据文件
./deploy/single-container/migrate.sh build       # web/dist + 镜像

./deploy/single-container/migrate.sh cutover --yes
./deploy/single-container/migrate.sh verify

# 失败时
./deploy/single-container/migrate.sh rollback --yes
```

## 备份内容

`/root/oas-migration-YYYY-MM-DD/`：

- `oas-all.bundle`：所有本地分支/tag/提交（含未推送的本地补丁）；
- `backup/pre-oasgate-YYYY-MM-DD` 本地 tag；
- `oas-config.tgz`：`config/`；
- `container-root/android`、`container-root/uiautomator2`：旧容器可写层数据；
- `cockpit.db`、`ai-settings.json`、`oas-service.json`；
- `head.before`、`status.before`、`branches.before`、`config.sha256.before`。

## 迁移后必须确认

```bash
OAS=/mnt/user/appdata/yys-unraid-redroid/OnmyojiAutoScript
git -C "$OAS" rev-parse --abbrev-ref HEAD     # local-patches
git -C "$OAS" rev-parse --short HEAD          # 迁移前 HEAD
git -C "$OAS" status --porcelain              # 原有未跟踪 .bak 之外应无变化
git -C "$OAS" show --stat --oneline HEAD      # 本地补丁还在

curl -s http://172.31.99.3:8765/api/health | python3 -m json.tool
docker exec oas-gate adb devices
```

`health` 期望 `oas_mode=supervised`；OAS server 由 gateway 的 supervisor 管理。

## 网络变化

新容器接双网络（不能 host network：宿主机到不了 br0 上的 redroid）：

- `br0` `192.168.1.208`：访问 redroid `206/207:5555`，也是 OASX/面板的 LAN 地址；
- `yys-gate` `172.31.99.3`：宿主机访问 gateway / OAS HTTP；
- 面板：`http://192.168.1.208:8765`（局域网）或 `http://172.31.99.3:8765`（宿主机）；
- OASX：`http://192.168.1.208:22267`；
- 不需要 OASX 时把 compose 的 `OAS_WEB_HOST` 改成 `127.0.0.1`。

## 回滚

```bash
./deploy/single-container/migrate.sh rollback --yes
```

会 down 新容器、`docker start oas`、恢复宿主机 gateway。
OAS 目录全程未搬迁，回滚不需要恢复代码。

## 迁移后访问

- 面板（局域网）：`http://192.168.1.208:8765`
- 宿主机内部：`http://172.31.99.3:8765`
- OASX：`http://192.168.1.208:22267`
- 宿主机上的 agent 工具需要显式指定：

  ```bash
  GATEWAY_URL=http://172.31.99.3:8765 ./scripts/doctor.sh --json
  GATEWAY_URL=http://172.31.99.3:8765 ./scripts/status.sh --json
  ```

旧的 `http://192.168.1.200:8765` 不再由宿主机进程提供；单容器不发布 host port。

## 注意

- 在跑任务的内存状态不会迁移；先等任务结束或主动停止；
- 容器内额外数据只发现 `.android` 和 `.uiautomator2`，脚本已备份；
- 旧容器/镜像观察 72 小时后再删；
- 本地补丁在 `local-patches` ahead 1 时，不要点「快进更新」期望自动合并。
