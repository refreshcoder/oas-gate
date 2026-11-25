/** 时间轴轨道排布：把「某时刻的任务」分配到上下几行，避免文字互相压叠。 */

import { toMin, pct, type Block } from './timeline';

export interface Tick {
  block: Block;
  /** 窗口内百分比位置 */
  x: number;
  /** 所在行（0 起） */
  lane: number;
  /** 文字向左展开（靠右边缘时） */
  flip: boolean;
}

/**
 * 贪心分行：同一行内两个标记的横向间距 >= minGapPct 才允许共存。
 *
 * 用百分比而不是像素，是因为窗口宽度随容器变化；按「标签大约占多少百分比」
 * 估一个保守值即可，宁可多分一行也不要文字叠在一起。
 */
export function layoutTicks(
  blocks: Block[],
  win: [number, number],
  minGapPct = 12,
  flipThreshold = 85,
): { ticks: Tick[]; lanes: number } {
  const sorted = [...blocks]
    .filter((b) => Number.isFinite(toMin(b.s)))
    .sort((a, b) => toMin(a.s) - toMin(b.s));

  const laneLastX: number[] = [];
  const ticks: Tick[] = [];

  for (const b of sorted) {
    const x = pct(toMin(b.s), win);
    let lane = laneLastX.findIndex((last) => x - last >= minGapPct);
    if (lane === -1) {
      lane = laneLastX.length;
      laneLastX.push(x);
    } else {
      laneLastX[lane] = x;
    }
    ticks.push({ block: b, x, lane, flip: x > flipThreshold });
  }

  return { ticks, lanes: Math.max(1, laneLastX.length) };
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

/** 根据窗口跨度选择刻度间隔，保证标签不挤。 */
export function stepFor(win: [number, number]): number {
  const span = win[1] - win[0];
  if (span <= 360) return 30;
  if (span <= 720) return 60;
  return 120;
}
