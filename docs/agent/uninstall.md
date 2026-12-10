# 卸载（给 agent）

> 破坏性操作。执行前必须让用户确认：**是否保留 OAS 账号配置、事件历史和学到的弹窗模板**。

## 0. 先备份（默认建议）

```bash
tar czf oas-cockpit-backup-$(date +%F).tgz \
  <OAS_ROOT>/config \
  <OAS_ROOT>/tasks/GameUi/additional/learned \
  /root/oas-gate/gateway/engine/cockpit.db \
  /root/oas-gate/gateway/ai-settings.json \
  /root/oas-gate/gateway/oas-service.json 2>/dev/null || true
```

## 1. 停 gateway

```bash
pkill -f '[u]vicorn.run' || true
```

如果配置了 systemd/自启，先停掉对应服务再删。

## 2. 停 OAS 容器

```bash
# 只停
docker stop oas

# 或按 compose（当前实机是 yys 栈）
cd /mnt/disk1/appdata/yys-unraid-redroid
docker compose stop oas
```

**不要** `docker rm -v` 除非用户确认：OAS 的配置/日志在 bind mount 里，删容器一般不会丢，但 compose down 可能删网络。

## 3. 删本项目

```bash
rm -rf /root/oas-gate/gateway/.venv
rm -rf /root/oas-gate/web/node_modules /root/oas-gate/web/dist
# 需要彻底删代码时（用户确认后）：
# rm -rf /root/oas-gate
```

## 4. 数据清理（可选，需确认）

| 文件 | 删除影响 |
|---|---|
| `gateway/engine/cockpit.db` | 丢事件历史、运行记录、统计数据 |
| `gateway/ai-settings.json` | 丢 AI key/模式 |
| `gateway/oas-service.json` | 丢访问 token（重新启动会生成新的） |
| `<OAS_ROOT>/log/events` | 丢原始事件（时间轴/日志来源） |
| `<OAS_ROOT>/tasks/GameUi/additional/learned` | 丢学到的弹窗模板 |

**不要**删除 `<OAS_ROOT>/config/*.json`，除非用户明确要清账号。

## 5. 收尾

- 如果开了端口/反代，移除 8765 的映射；
- 如果装过每日同步 timer，停用并删除；
- 确认没有残留进程：`ps aux | grep -E 'uvicorn|oas_runner'`；
- 确认容器：`docker ps -a --filter name=oas`。

## 6. 卸载后验证

```bash
ss -ltnp | grep 8765 || echo "gateway port closed"
docker inspect oas --format '{{.State.Status}}' 2>/dev/null || echo "oas container gone"
```

报告实际输出，不要只说“已卸载”。
