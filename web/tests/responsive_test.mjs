/** 响应式相关纯逻辑：容器宽度 -> 聚合宽度 / 刻度密度 */
import { gapPctFor, compactFor, layoutTicks } from '../src/lib/timeline.points.ts';
const eq=(a,b,l)=>{const A=JSON.stringify(a),B=JSON.stringify(b);console.log(A===B?'✓':'✗',l,A===B?'':`got ${A} want ${B}`);return A===B;};
let ok=true;

// 桌面 1200px：150/1200 = 12.5%
ok &= eq(Math.round(gapPctFor(1200)), 13, '1200px -> 13%');
// 窄屏 360px：150/360 = 41.7% -> 封顶 40%
ok &= eq(Math.round(gapPctFor(360)), 40, '360px -> 40%（封顶）');
// 下限 8%（宽屏不浪费横向分辨率）
ok &= eq(gapPctFor(5000), 8, '超宽 -> 8%');
// 极窄也是 40%
ok &= eq(gapPctFor(100), 40, '极窄封顶 40%');
// 0 宽度兜底
ok &= eq(gapPctFor(0), 12, '0 宽兜底 12');

// 紧凑模式
ok &= eq(compactFor(360), true, '360 紧凑');
ok &= eq(compactFor(480), false, '480 不紧凑');
ok &= eq(compactFor(1200), false, '1200 不紧凑');
ok &= eq(compactFor(0), false, '0 宽默认不紧凑');

// 窄屏：同样的数据要**合得更狠**（聚合宽度 = 标签宽度），而不是堆成好几行。
// 旧断言（密集必须 >=3 行）记录的正是“整屏竖排”那个 bug。
const win=[360,1440];
const mk=(s)=>({task:'T',s,e:s,st:'planned'});
const dense=[mk('08:05'),mk('08:20'),mk('09:05'),mk('13:00')];
const narrow=layoutTicks(dense, win, gapPctFor(360));
const wide=layoutTicks(dense, win, gapPctFor(1200));
ok &= eq(narrow.lanes, 1, `窄屏仍然 1 行（实际 ${narrow.lanes}）`);
ok &= eq(narrow.ticks.length, 1, '窄屏 40% 宽度 -> 4 条全合进 1 个标记');
ok &= eq(narrow.ticks[0].count, 4, '标记计数 4');
ok &= eq(wide.ticks.length, 2, '桌面 13% 宽度 -> 08:05~09:05 合并、13:00 单独');
ok &= eq(narrow.ticks.length < wide.ticks.length, true, '窄屏合并更狠（标记更少）');
ok &= eq(wide.lanes, 1, '桌面也是 1 行');

console.log(ok?'\nALL PASS':'\nFAIL');
process.exit(ok?0:1);
