/**
 * 展示状态：RUNNING 但没任务时应显示「待命」，不能和「空闲」文案打架。
 */
import { displayState } from '../src/lib/status.ts';

let failed = 0;
const eq = (name, got, want) => {
  if (JSON.stringify(got) !== JSON.stringify(want)) { failed++; console.log(`✗ ${name}: ${got} != ${want}`); }
  else console.log(`✓ ${name}`);
};

const mk = (state, task, step = '') => ({ state, current: { task, step } });

eq('运行中且有任务', displayState(mk('RUNNING', 'WantedQuests', '执行中')), 'RUNNING');
eq('运行中但任务是 —', displayState(mk('RUNNING', '—', '空闲 · 等待下一次调度')), 'STANDBY');
eq('运行中且 step 空闲', displayState(mk('RUNNING', 'Orochi', '空闲 · 等待下一次调度')), 'STANDBY');
eq('空闲就是空闲', displayState(mk('IDLE', '—')), 'IDLE');
eq('未收到快照', displayState(undefined), 'IDLE');
eq('需处理优先', displayState(mk('NEEDS_HUMAN', '—', '空闲')), 'NEEDS_HUMAN');

if (failed) { console.log(`\n${failed} failed`); process.exit(1); }
console.log('\n全部通过');
