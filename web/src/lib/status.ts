import type { Account } from './types';
import type { DisplayState } from './types';

/**
 * 展示状态：区分「引擎在跑任务」和「引擎活着但空闲」。
 *
 * OAS 的 RUNNING 是脚本进程状态：任务之间等待调度时它仍然是 RUNNING，
 * 但 current.task 是 "—"、step 是「空闲 · 等待下一次调度」。
 * 直接拿 RUNNING 显示绿色 ▶ 会和下面「空闲」打架，于是单独给一个 STANDBY。
 */
export function displayState(a: Pick<Account, 'state' | 'current'> | undefined | null): DisplayState {
  if (!a) return 'IDLE';
  const cur = a.current;
  if (a.state === 'RUNNING') {
    const task = String(cur?.task ?? '').trim();
    const step = String(cur?.step ?? '');
    if (!task || task === '—' || task === '-' || step.startsWith('空闲')) return 'STANDBY';
  }
  return a.state;
}
