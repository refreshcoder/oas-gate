# OAS local patches

这些补丁从 `local-patches` 拆出，基线为 `nearaura/OnmyojiAutoScript@dev`。

```text
base: 349ab8238ae55dbf0f32af2ad42b3c040b876f03
```

应用顺序：

```bash
cd /path/to/OnmyojiAutoScript
git checkout --detach <manifest.base.commit>
git reset --hard <manifest.base.commit>
for p in /path/to/oas-patches/0*.patch; do
  git apply --3way --whitespace=nowarn "$p" || exit 1
done
```

当前只包含 4 个已验证补丁：

- `0001` learned_closers
- `0002` RES_SNAPSHOT
- `0003` scheduler pending / Restart 连败
- `0004` scheduler pending 防抖

注意：

- `0003` 在 nearaura/dev 的 `wait_until` 上与 upstream 新增的到期检查有重叠，已合并两边逻辑；
- 不要直接应用 `local-patches` 的原始 53 个提交；
- 更新 upstream 后必须重新验证补丁可应用性。

## 0005 report OCR

在 Hunt / DemonEncounter / WantedQuests / Delegation 的关键界面做一次全屏 OCR，
只记录 `REPORT_OCR` 原始文本；gateway 负责解析伤害/评分/奖励。识别失败不会影响任务。

## 0006 stuck battle guard

战斗类长等待标记（BATTLE_STATUS_S）在普通点击时不再被清掉，并重置 300s 长计时；
同时给 Notifier 初始化失败加兜底，避免 `Notifier has no attribute required`。

## 0007 script router await

OAS `/{(account)}/start|stop` 路由里漏了 `await`，导致面板/网关点击开始、停止
只是创建协程但没有真正启动进程。补上 await 后 MAVEL 这类进程退出后的账号才能重新启动。
