/** 时间轴窗口：now 出窗的判定与「回到当前」。 */
import { windowFor, pct, inWindow } from '../src/lib/timeline.ts';
const eq=(a,b,l)=>{const A=JSON.stringify(a),B=JSON.stringify(b);console.log(A===B?'✓':'✗',l,A===B?'':`got ${A} want ${B}`);return A===B;};
let ok=true;

// 18h 窗口固定 06:00-24:00，不看 now
{
  const [a,b] = windowFor(18, 300);   // now=05:00
  ok &= eq([a,b], [360, 1440], '18h 固定 06:00-24:00');
  // 05:00 在窗外 -> 应提示回到当前
  ok &= eq(inWindow(300,[a,b]), false, '05:00 在 18h 窗外（左侧）');
}

// 6h 窗口以 now 为中心
{
  const [a,b] = windowFor(6, 720);    // now=12:00
  ok &= eq(b-a, 360, '6h 跨度 360 分钟');
  ok &= eq(a <= 720 && 720 <= b, true, 'now 落在 6h 窗口内');
  const x = pct(720,[a,b]);
  ok &= eq(x > 0 && x < 100, true, 'now 在窗口中部');
  ok &= eq(inWindow(720,[a,b]), true, 'inWindow 判定 now 在窗内');
}

// 凌晨 now：6h 窗口不能越界到负数
{
  const [a,b] = windowFor(6, 30);     // now=00:30
  ok &= eq(a >= 0, true, '6h 凌晨窗口不越界');
  ok &= eq(b <= 1440, true, '6h 凌晨窗口不超过 24:00');
  ok &= eq(a <= 30 && 30 <= b, true, '00:30 仍在窗口内');
}

// 深夜 now：不越过 24:00
{
  const [a,b] = windowFor(6, 1430);   // now=23:50
  ok &= eq(b <= 1440, true, '6h 深夜窗口不超过 24:00');
  ok &= eq(a <= 1430 && 1430 <= b, true, '23:50 仍在窗口内');
}

// 18h 窗口下 now 在区间内的情形
{
  const [a,b] = windowFor(18, 720);
  ok &= eq(pct(720,[a,b]) >= 0 && pct(720,[a,b]) <= 100, true, '12:00 在 18h 窗口内');
}

// pct 会 clamp —— 这正是不能用它判断出窗的原因
{
  const [a,b] = windowFor(18, 300);
  ok &= eq(pct(300,[a,b]), 0, 'pct 对窗外时刻返回 0（已 clamp）');
  ok &= eq(pct(1439,[a,b]) <= 100, true, 'pct 永不返回 >100');
  ok &= eq(inWindow(300,[a,b]), false, '所以出窗判定必须用 inWindow');
}

console.log(ok?'ALL PASS':'FAIL');
process.exit(ok?0:1);
