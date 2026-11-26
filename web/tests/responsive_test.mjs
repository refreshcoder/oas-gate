/** 响应式相关纯逻辑：容器宽度 -> 分行间隔 / 刻度密度 */
import { gapPctFor, compactFor, layoutTicks } from '../src/lib/timeline.points.ts';
const eq=(a,b,l)=>{const A=JSON.stringify(a),B=JSON.stringify(b);console.log(A===B?'✓':'✗',l,A===B?'':`got ${A} want ${B}`);return A===B;};
let ok=true;

// 桌面 1200px：150/1200 = 12.5%
// 桌面 1200px：200/1200 = 16.7%
ok &= eq(Math.round(gapPctFor(1200)), 20, '1200px -> 20%（受下限约束）');
// 窄屏 360px：200/360 = 55.6%
ok &= eq(Math.round(gapPctFor(360)), 56, '360px -> 56%');
// 下限 20%（长任务名需要更多空间）
ok &= eq(gapPctFor(5000), 20, '超宽仍保底 20%');
// 上限 80%
ok &= eq(gapPctFor(100), 80, '极窄封顶 80%');
// 0 宽度兜底
ok &= eq(gapPctFor(0), 20, '0 宽兜底 20');

// 紧凑模式
ok &= eq(compactFor(360), true, '360 紧凑');
ok &= eq(compactFor(480), false, '480 不紧凑');
ok &= eq(compactFor(1200), false, '1200 不紧凑');
ok &= eq(compactFor(0), false, '0 宽默认不紧凑');

// 窄屏下密集任务必须分到不同行（用 42% 间隔）
const win=[360,1440];
const mk=(s)=>({task:'T',s,e:s,st:'planned'});
const dense=[mk('08:05'),mk('08:20'),mk('09:05'),mk('13:00')];
const narrow=layoutTicks(dense, win, gapPctFor(360));
ok &= eq(narrow.lanes >= 3, true, `窄屏密集至少 3 行（实际 ${narrow.lanes}）`);
// 相邻两个（08:05/08:20）必须不同行
const a0=narrow.ticks[0], a1=narrow.ticks[1];
ok &= eq(a0.lane !== a1.lane, true, '08:05 与 08:20 不同行');
// 桌面下同位置应能同处一行
const wide=layoutTicks(dense, win, gapPctFor(1200));
ok &= eq(wide.lanes < narrow.lanes, true, '桌面行数少于窄屏');

console.log(ok?'\nALL PASS':'\nFAIL');
process.exit(ok?0:1);
