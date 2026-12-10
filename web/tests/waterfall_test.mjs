/**
 * 垂直时间轴布局的纯函数测试（含跨午夜、缺时长、空闲折叠）。
 *
 * 目标行为：
 *   - 已执行任务画真实起止（at − duration_s），不是点；
 *   - 计划任务虚线，时刻已过且没跑过标「未执行」；
 *   - 间隔 ≥12 分钟折叠成空闲行，活动段等比；
 *   - 跨午夜 clamp 到 00:00；
 *   - 运行中从 startedAt 画到 now。
 */
import { toBars, layoutVertical, layoutSlots, layoutHours, layoutAgenda, mergeBars, frameRows, fmtGap, hhmm } from '../src/lib/waterfall.ts';

let failed = 0;
function eq(name, got, want) {
  const g = JSON.stringify(got), w = JSON.stringify(want);
  if (g !== w) { failed++; console.log(`✗ ${name}\n   got  ${g}\n   want ${w}`); }
  else console.log(`✓ ${name}`);
}
function ok(name, cond) { eq(name, !!cond, true); }

const now = new Date(2026, 11, 10, 12, 0, 0);
const at = (h, m) => new Date(2026, 11, 10, h, m, 0).toISOString();

// 1) toBars：运行记录 -> 真实区间
{
  const bars = toBars(
    [
      { task: 'Orochi', label: '御魂', result: 'ok', at: at(9, 10), duration_s: 600 },
      { task: 'Orochi', label: '御魂', result: 'fail', at: at(9, 25), duration_s: 300 },
    ],
    [{ task: 'Hunt', label: '狩猎', s: '13:00', day: '今天' }],
    { task: 'Hunt', task_label: '狩猎', startedAt: new Date(2026, 11, 10, 11, 50).getTime() },
    [{ task: 'Hunt', avg_duration_s: 450 }],
    now,
  );
  ok('bars 数量 = 4（2 run + 1 plan + 1 running）', bars.length === 4);
  const first = bars.filter((b) => b.st === 'ok')[0];
  eq('已完成起点 = at - duration', [hhmm(first.start), hhmm(first.end)], ['09:00', '09:10']);
  const fail = bars.filter((b) => b.st === 'fail')[0];
  eq('失败区间', [hhmm(fail.start), hhmm(fail.end)], ['09:20', '09:25']);
  const run = bars.find((b) => b.st === 'run');
  eq('运行中画到 now', [hhmm(run.start), hhmm(run.end)], ['11:50', '12:00']);
  // 运行中 11:50–12:00，计划 13:00 在之后 -> 两条都应保留
  ok('运行中不吞掉之后的计划点', bars.some((b) => b.st === 'plan'));
}

// 2) 计划 / 未执行
{
  const bars = toBars(
    [],
    [
      { task: 'PlanA', label: '计划A', s: '13:00', day: '今天' },
      { task: 'OldB', label: '旧任务B', s: '08:00', day: '今天' },
    ],
    undefined,
    [{ task: 'PlanA', avg_duration_s: 600 }],
    now,
  );
  const plan = bars.find((b) => b.label === '计划A');
  eq('计划条用均值估时', [plan.st, hhmm(plan.start), hhmm(plan.end)], ['plan', '13:00', '13:10']);
  const missing = bars.find((b) => b.label === '旧任务B');
  eq('计划已过且无记录 = 未执行', missing?.st, 'missing');
}

// 3) 行式布局：每任务一行、保底高度、空闲折叠、现在线
{
  const bars = toBars(
    [
      { task: 'A', label: 'A', result: 'ok', at: at(9, 10), duration_s: 600 },
      { task: 'B', label: 'B', result: 'ok', at: at(9, 25), duration_s: 300 },
      { task: 'C', label: 'C', result: 'ok', at: at(11, 30), duration_s: 1800 },
    ],
    [], undefined, [], now,
  );
  const lay = layoutVertical(bars, 12 * 60, {});
  const barRows = lay.rows.filter((r) => r.kind === 'bar');
  eq('3 条任务 = 3 行', barRows.length, 3);
  eq('行序：空闲 / A / B / 空闲 / C / 空闲', lay.rows.map((r) => r.kind),
    ['idle', 'bar', 'bar', 'idle', 'bar', 'idle']);
  ok('总高 >= 140（固定行高后仍可读）', lay.totalH >= 140);
  ok('每行固定 22px（基轴等距刻度，标签不会叠）', barRows.every((r) => r.h === 22));
  ok('now 落在尾部空闲行（有时间线）', lay.nowY !== null);
  eq('汇总 ok=3', lay.summary.ok, 3);
  // A 09:10 -> B 09:20 间隔 10 分钟 < 30，不生成空闲行
  eq('空闲行 2 个（开盘前 + 中段 + 收尾 = 3？按 ≥30min 判定）', lay.rows.filter((r) => r.kind === 'idle').length, 3);
  eq('活动段顺序仍是 09:00 -> 09:20 -> 11:00', barRows.map((r) => hhmm(r.bar.start)), ['09:00', '09:20', '11:00']);
}

// 4) 跨午夜 clamp
{
  const bars = toBars(
    [{ task: 'Mid', label: '午夜', result: 'ok', at: at(0, 10), duration_s: 1800 }],
    [], undefined, [], now,
  );
  eq('起点 clamp 到 00:00', hhmm(bars[0].start), '00:00');
  eq('终点仍是真实完成时刻', hhmm(bars[0].end), '00:10');
}

// 5) 缺时长 -> 零宽条（渲染层给最小高度）
{
  const bars = toBars(
    [{ task: 'NoDur', label: '无时长', result: 'fail', at: at(10, 0), duration_s: null }],
    [], undefined, [], now,
  );
  eq('缺时长起点=终点', bars[0].start, bars[0].end);
  eq('结果仍是失败', bars[0].st, 'fail');
}

// 6) 空闲文案
eq('fmtGap 2h13m', fmtGap(0, 133), '2h13m');
eq('fmtGap 45m', fmtGap(0, 45), '45m');

// 6.5) 30 分钟槽位表：刻度和现在线
{
  const bars = toBars(
    [
      { task: 'A', label: 'A', result: 'ok', at: at(9, 10), duration_s: 600 },
      { task: 'B', label: 'B', result: 'ok', at: at(9, 35), duration_s: 300 },
    ],
    [], undefined, [], now,
  );
  const lay = layoutSlots(bars, 12 * 60, { slotMin: 30, slotH: 16 });
  eq('一天 48 个 30 分钟槽', lay.rows.length, 48);
  eq('每格 16px（等距刻度）', new Set(lay.rows.map((r) => r.h)).size, 1);
  eq('09:10 的任务落在 09:00 格', lay.rows[18].bars.length, 1);
  eq('09:35 的任务落在 09:30 格', lay.rows[19].bars.length, 1);
  eq('12:00 的 now 线在中间', Math.round(lay.nowY), 48 * 16 / 2);
  eq('汇总 ok=2', lay.summary.ok, 2);
}

// 6.6) 1 小时刻度：格内按真实分钟定位、条高=时长
{
  const bars = toBars(
    [
      { task: 'A', label: 'A', result: 'ok', at: at(8, 15), duration_s: 300 },
      { task: 'B', label: 'B', result: 'ok', at: at(9, 5), duration_s: 600 },
    ],
    [], undefined, [], now,
  );
  const lay = layoutHours(bars, 12 * 60, { hourH: 60 });
  eq('24 个小时刻度', lay.rows.length, 24);
  eq('每格 60px（1 分钟=1px）', new Set(lay.rows.map((r) => r.h)).size, 1);
  const a = lay.rows[8].bars[0];
  eq('08:10 起始偏移 10px', [a.top, a.h], [10, 5]);
  const b = lay.rows[8].bars[1];
  eq('跨小时截断到本格末尾（55+5）', [b.top, b.h], [55, 5]);
  eq('now 线 = 当天分钟数', Math.round(lay.nowY), 12 * 60);
  eq('重叠泳道 2 条', new Set(lay.rows[8].bars.map((x) => x.lanes)).size, 1);
  eq('总高 24*60', lay.totalH, 1440);
}

// 6.7) 小时分组：一行一个任务，只表相对先后
{
  const bars = toBars(
    [
      { task: 'A', label: 'A', result: 'ok', at: at(8, 3), duration_s: 60 },
      { task: 'B', label: 'B', result: 'fail', at: at(8, 9), duration_s: 120 },
      { task: 'C', label: 'C', result: 'ok', at: at(9, 10), duration_s: 480 },
    ],
    [], undefined, [], now,
  );
  const lay = layoutAgenda(bars, 8 * 60 + 30, { hourH: 18, taskH: 18 });
  const hours = lay.rows.filter((r) => r.kind === 'hour');
  eq('24 个小时刻度行', hours.length, 24);
  eq('每小时恒定 18px', new Set(hours.map((r) => r.h)).size, 1);
  const rows8 = lay.rows.filter((r) => r.kind === 'task' && r.hour === 8);
  eq('08 点两行任务', rows8.map((r) => r.bar.label), ['A', 'B']);
  eq('任务行等宽高 18', rows8.every((r) => r.h === 18), true);
  eq('now 标记在 08 点刻度', lay.nowY, 8 * 18 + 9);
  eq('顺序按开始时间', lay.rows.filter((r) => r.kind === 'task').map((r) => r.bar.label), ['A', 'B', 'C']);
}

// 7) 连续同任务合并（固定帧高的前提）
{
  const bars = toBars(
    [
      { task: 'A', label: 'A', result: 'ok', at: at(9, 10), duration_s: 120 },
      { task: 'A', label: 'A', result: 'fail', at: at(9, 20), duration_s: 120 },
      { task: 'A', label: 'A', result: 'ok', at: at(9, 30), duration_s: 120 },
    ],
    [], undefined, [], now,
  );
  const merged = mergeBars(bars, 30);
  eq('同任务 3 次合并成 1 行', merged.length, 1);
  eq('count=3', merged[0].count, 3);
  eq('状态取最差（fail）', merged[0].st, 'fail');
  ok('busy 累加约 6 分钟', Math.abs((merged[0].busy ?? 0) - 6) < 0.01);
}

// 8) 固定帧高：裁掉顶部、保留最近
{
  const bars = toBars(
    [
      { task: 'A', label: 'A', result: 'ok', at: at(8, 0), duration_s: 600 },
      { task: 'B', label: 'B', result: 'ok', at: at(9, 0), duration_s: 600 },
      { task: 'C', label: 'C', result: 'ok', at: at(10, 0), duration_s: 600 },
    ],
    [], undefined, [], now,
  );
  const lay = layoutVertical(bars, 12 * 60, {});
  ok('自然高度大于帧高', lay.totalH > 90);
  const framed = frameRows(lay, 90);
  ok('帧高 90 时折叠了顶部', framed.hidden > 0 && framed.offset > 0);
  ok('可见行都在窗口内', framed.rows.every((r) => r.y + r.h > framed.offset));
  ok('最后一行仍然可见（now 附近）', framed.rows.some((r) => r.y + r.h >= lay.totalH - 1));
}

if (failed) { console.log(`\n${failed} failed`); process.exit(1); }
console.log('\n全部通过');
