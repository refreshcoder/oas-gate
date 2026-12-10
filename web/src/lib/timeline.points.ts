/** 时间轴轨道排布：把「某时刻的任务」分配到上下几行，避免文字互相压叠。 */

import { toMin, pct, type Block } from './timeline.ts';

export interface Tick {
  block: Block;
  /** 窗口内百分比位置 */
  x: number;
  /** 所在行（0 起） */
  lane: number;
  /** 文字向左展开（靠右边缘时） */
  flip: boolean;
  /** 这个标记里合并了多少个事件（1 = 没合并） */
  count: number;
  /** 合并时最后一个事件的时刻，渲染成 `11:48–12:47` */
  until?: string;
  /** 桶内全部事件（tooltip 用；count===1 时就是 [block]） */
  merged: Block[];
}

/**
 * 时间轴轨道排布：把「某时刻的任务」分配到上下几行。
 *
 * **先聚合，再分道**。
 *
 * 旧实现只做贪心分行：每个点都要带上 `HH:MM + 任务名`（≈85px），挤不下就换一行。
 * 实测：25 分钟里 35 条事件 → 24 行，整块屏变成一列竖排文字，13:00–16:00
 * 大片空白反而什么也没说。窗口越短越惨。
 *
 * 现在同一个标签宽度内的连续事件合并成一个标记（`11:48–12:47 ×36`），
 * 桶宽上限就是 `minGapPct`，所以标签永远不会互相压；分行数自然降到 1–3 行。
 * 明细表仍然逐条列出全部事件，tooltip 也能展开，信息一点没丢。
 */
export function layoutTicks(
  blocks: Block[],
  win: [number, number],
  /** 标签大约占多少百分比（既是分道间隔，也是聚合宽度） */
  minGapPct = 12,
  flipThreshold = 85,
): { ticks: Tick[]; lanes: number } {
  const sorted = [...blocks]
    .filter((b) => Number.isFinite(toMin(b.s)))
    .sort((a, b) => toMin(a.s) - toMin(b.s));

  // 1) 聚合成桶：桶首到当前事件的跨度 < minGapPct 就继续合
  const buckets: Block[][] = [];
  let startX = -Infinity;
  for (const b of sorted) {
    const x = pct(toMin(b.s), win);
    if (buckets.length && x - startX < minGapPct) {
      buckets[buckets.length - 1].push(b);
    } else {
      buckets.push([b]);
      startX = x;
    }
  }

  // 2) 每个桶一个标记，按「标签能否共存」贪心分道
  const laneRight: number[] = [];
  const ticks: Tick[] = [];

  for (const group of buckets) {
    const head = group[0];
    const x = pct(toMin(head.s), win);
    const flip = x > flipThreshold;
    const left = flip ? x - minGapPct : x;
    const right = flip ? x : x + minGapPct;

    let lane = laneRight.findIndex((prevRight) => left >= prevRight);
    if (lane === -1) {
      lane = laneRight.length;
      laneRight.push(right);
    } else {
      laneRight[lane] = right;
    }
    ticks.push({
      block: head,
      x,
      lane,
      flip,
      count: group.length,
      until: group.length > 1 ? group[group.length - 1].s : undefined,
      merged: group,
    });
  }

  return { ticks, lanes: Math.max(1, laneRight.length) };
}

/** 每隔 stepMin 分钟一个刻度，用于画时间网格和时刻标签。 */
export function axisTicks(win: [number, number], stepMin: number): { min: number; x: number }[] {
  const [w0, w1] = win;
  const out: { min: number; x: number }[] = [];
  const first = Math.ceil(w0 / stepMin) * stepMin;
  for (let m = first; m <= w1; m += stepMin) {
    out.push({ min: m, x: pct(m, win) });
  }
  return out;
}

/**
 * 聚合宽度：一个标记（点点 + `11:48–12:47 ×36` 这种文字）大约占多少百分比。
 *
 * 旧版本这玩意叫「分道间隔」：挤不下就换一行。实测 25 分钟 35 条 -> 24 行竖排，
 * 所以现在它只决定**多宽的事件合进同一个标记**，不再决定行数。
 * 因此下限可以放到 8%（宽屏不再浪费横向分辨率），上限 40% 防窄屏只剩一个点。
 */
export function gapPctFor(containerPx: number, labelPx = 150): number {
  if (!containerPx || containerPx <= 0) return 12;
  return Math.min(40, Math.max(8, (labelPx / containerPx) * 100));
}

/** 窄屏只保留起始时刻（不显示任务名），避免挤成一团 */
export function compactFor(containerPx: number): boolean {
  return containerPx > 0 && containerPx < 480;
}

/** 根据窗口跨度选择刻度间隔，保证标签不挤。 */
export function stepFor(win: [number, number]): number {
  const span = win[1] - win[0];
  if (span <= 360) return 30;
  if (span <= 720) return 60;
  return 120;
}
