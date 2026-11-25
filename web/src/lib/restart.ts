/**
 * 需重启批次条的状态模型（UI-SPEC §4.5）。
 *
 * 关键语义：**「已保存」≠「已生效」**。
 *
 * 一个 requires_restart 的改动有三个阶段：
 *   1. 编辑中   —— 在 draft 里，还没保存
 *   2. 已保存   —— 写进配置了，但引擎还在跑旧值
 *   3. 已生效   —— 重启任务后才真正生效
 *
 * 批次条必须覆盖阶段 2→3，而不是随保存一起清空——否则用户以为改完了，
 * 实际没生效。这正是 UI-SPEC 说的「防『改了半天忘了生效』的关键」。
 *
 * 「稍后」不清空批次：切账号回来还在，直到处理或撤销。
 */

export interface AwaitingRestart {
  key: string;
  savedValue: unknown;
  /** 保存时间戳，用于展示 */
  at: number;
}

/** 保存后：把需重启的改动从 pending 挪进 awaitingRestart */
export function promoteToAwaiting(
  pending: { key: string; to: unknown; requiresRestart: boolean }[],
  now = Date.now(),
): AwaitingRestart[] {
  return pending
    .filter((p) => p.requiresRestart)
    .map((p) => ({ key: p.key, savedValue: p.to, at: now }));
}

/** 再次保存时：同 key 的旧条目被新值覆盖（不要堆两份） */
export function mergeAwaiting(
  existing: AwaitingRestart[],
  incoming: AwaitingRestart[],
): AwaitingRestart[] {
  const map = new Map(existing.map((e) => [e.key, e]));
  for (const i of incoming) map.set(i.key, i);
  return [...map.values()];
}

/** 重启成功后清空 */
export function clearAwaiting(): AwaitingRestart[] {
  return [];
}

/**
 * 撤销一批待生效改动：把值改回「生效中」的旧值。
 *
 * 语义：awaiting 里的 key，其**当前生效值**是重启前的值。
 * 撤销 = 把配置写回那个值。
 */
export function undoValues(
  awaiting: AwaitingRestart[],
  effectiveValues: Record<string, unknown>,
): Record<string, unknown> {
  const out: Record<string, unknown> = {};
  for (const a of awaiting) {
    if (Object.prototype.hasOwnProperty.call(effectiveValues, a.key)) {
      out[a.key] = effectiveValues[a.key];
    }
  }
  return out;
}

/** 批次条上的一句话摘要 */
export function restartSummary(awaiting: AwaitingRestart[], max = 2): string {
  if (!awaiting.length) return '';
  const labels = awaiting.slice(0, max).map((a) => a.key.split('.').pop());
  const more = awaiting.length > max ? ` 等 ${awaiting.length} 项` : '';
  return labels.join('、') + more;
}
