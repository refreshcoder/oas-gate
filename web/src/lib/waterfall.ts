/**
 * 垂直时间轴（waterfall）的数据模型与布局。
 *
 * 为什么是垂直：横向轴按宽度百分比映射，PC 和手机必然两套密度；
 * 垂直轴从上往下，宽度只影响标签放哪，两端共用同一套结构。
 *
 * 为什么折叠空闲：单次任务常见 2–6 分钟，24h 等比（1px/min）下只有 1–3px 高，
 * 等于看不见。这里把 ≥gapMin 的空档压成一行「空闲 2h13m」，
 * 活动段严格等比；展开/缩放留到后续版本。
 */

export const DAY_MIN = 1440;

export type BarState = 'ok' | 'fail' | 'abort' | 'skip' | 'run' | 'plan' | 'missing';

export interface RunLike {
  task?: string;
  label?: string;
  result?: string;
  at?: string;
  duration_s?: number | null;
  why?: string;
}

export interface SchedLike {
  task?: string;
  label?: string;
  s?: string;
  st?: string;
  day?: string;
  next_run?: string;
}

export interface StatLike {
  task?: string;
  label?: string;
  avg_duration_s?: number | null;
}

export interface Bar {
  key: string;
  /** 原始任务名（服务端 raw，用于日志过滤） */
  raw: string;
  /** 展示名（中文） */
  label: string;
  st: BarState;
  /** 当天分钟数，0–1440 */
  start: number;
  end: number;
  estimated?: boolean;
  why?: string;
}

export interface BarBox {
  bar: Bar;
  /** 相对活动段顶部的像素偏移 */
  y: number;
  h: number;
  /** 并排泳道；重叠时 >1 */
  lane: number;
  lanes: number;
  /** 与上一条标签太近时不再画文字（仍可 hover/点击） */
  showLabel: boolean;
}

export interface ActiveSeg {
  kind: 'active';
  start: number;
  end: number;
  y: number;
  h: number;
  bars: BarBox[];
  ticks: Array<{ y: number; label: string }>;
}

export interface IdleSeg {
  kind: 'idle';
  from: number;
  to: number;
  y: number;
  h: number;
}

export type Seg = ActiveSeg | IdleSeg;

export interface Layout {
  segs: Seg[];
  totalH: number;
  scale: number;
  nowY: number | null;
  summary: Record<BarState, number>;
}

const pad2 = (n: number) => String(n).padStart(2, '0');

export function hhmm(min: number): string {
  const m = Math.max(0, Math.min(DAY_MIN, Math.round(min)));
  return `${pad2(Math.floor(m / 60) % 24)}:${pad2(m % 60)}`;
}

/** ISO -> 当天分钟数（本地时区）。无效返回 NaN。 */
export function minuteOf(iso?: string | null): number {
  if (!iso) return NaN;
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return NaN;
  return d.getHours() * 60 + d.getMinutes() + d.getSeconds() / 60;
}

export function sameDay(iso: string | undefined | null, day: Date): boolean {
  if (!iso) return false;
  const d = new Date(iso);
  return !Number.isNaN(d.getTime())
    && d.getFullYear() === day.getFullYear()
    && d.getMonth() === day.getMonth()
    && d.getDate() === day.getDate();
}

function stOf(result?: string): BarState {
  switch (String(result || '').toLowerCase()) {
    case 'ok': return 'ok';
    case 'fail': return 'fail';
    case 'abort': return 'abort';
    case 'skip': return 'skip';
    default: return 'skip';
  }
}

/** 时长估算：优先 7 天均值，没有就 10 分钟并标「估」。 */
export function estimateMinutes(task: string, stats: StatLike[]): { min: number; estimated: boolean } {
  for (const s of stats) {
    if (!s) continue;
    if ((s.task && s.task === task) || (s.label && s.label === task)) {
      const v = Number(s.avg_duration_s ?? 0);
      if (v > 0) return { min: v / 60, estimated: true };
    }
  }
  return { min: 10, estimated: true };
}

/**
 * 把 runs / schedule / current 统一成时间条。
 *
 * @param now 当天时刻（测试可注入）
 */
export function toBars(
  runs: RunLike[],
  schedule: SchedLike[],
  current: { task?: string; task_label?: string; startedAt?: number } | undefined,
  stats: StatLike[],
  now: Date = new Date(),
): Bar[] {
  const day = new Date(now.getFullYear(), now.getMonth(), now.getDate());
  const nowMin = now.getHours() * 60 + now.getMinutes() + now.getSeconds() / 60;
  const out: Bar[] = [];
  const labels = new Map<string, string>();

  for (const r of runs || []) {
    if (!r || !sameDay(r.at, day)) continue;
    const end = minuteOf(r.at);
    if (!Number.isFinite(end)) continue;
    const durMin = Math.max(0, Number(r.duration_s ?? 0) / 60);
    const start = Math.max(0, end - durMin);
    const raw = String(r.task || '—');
    const label = String(r.label || raw);
    labels.set(label, label);
    out.push({
      key: `run-${raw}-${r.at}`,
      raw,
      label,
      st: stOf(r.result),
      start,
      end,
      why: r.why,
    });
  }

  const currentRaw = String(current?.task || '');
  const currentLabel = String(current?.task_label || currentRaw);
  if (currentRaw && currentRaw !== '—') labels.set(currentLabel, currentLabel);

  for (const s of schedule || []) {
    if (!s) continue;
    const day2 = s.day && s.day !== '今天' ? s.day : null;
    if (day2) continue;
    const iso = s.next_run || '';
    const at = iso ? minuteOf(iso) : NaN;
    const t = Number.isFinite(at) ? at : (() => {
      const m = /^(\d{1,2}):(\d{2})$/.exec(String(s.s || ''));
      return m ? Number(m[1]) * 60 + Number(m[2]) : NaN;
    })();
    if (!Number.isFinite(t) || t < 0 || t > DAY_MIN) continue;
    if (iso && !sameDay(iso, day)) continue;

    const raw = String(s.task || '—');
    const label = String(s.label || raw);
    labels.set(label, label);
    // 已经跑过的计划点不再重复画
    const ran = out.some((b) => b.label === label && b.st !== 'plan' && b.end >= t - 30);
    if (ran) continue;

    const est = estimateMinutes(raw, stats);
    const missing = t < nowMin - 5;
    out.push({
      key: `plan-${raw}-${t}`,
      raw,
      label,
      st: missing ? 'missing' : 'plan',
      start: t,
      end: t + (missing ? 6 : est.min),
      estimated: true,
    });
  }

  const started = Number(current?.startedAt ?? 0);
  if (currentRaw && currentRaw !== '—' && started > 0) {
    const d = new Date(started);
    if (d.getFullYear() === day.getFullYear() && d.getMonth() === day.getMonth() && d.getDate() === day.getDate()) {
      const start = Math.min(nowMin, Math.max(0, d.getHours() * 60 + d.getMinutes()));
      if (!out.some((b) => b.st === 'run' && b.label === currentLabel && Math.abs(b.start - start) < 1)) {
        out.push({
          key: `run-current-${started}`,
          raw: currentRaw,
          label: currentLabel,
          st: 'run',
          start,
          end: Math.max(start + 1, nowMin),
        });
      }
    }
  }

  out.sort((a, b) => a.start - b.start || a.end - b.end);
  return out;
}

interface LayoutOpts {
  pxPerMin?: number;
  /** 空闲段固定高度 */
  gapPx?: number;
  /** 间隔 ≥ gapMin 分钟才算空闲 */
  gapMin?: number;
  /** 总高上限，超出则等比缩小 */
  maxHeight?: number;
}

/** 把时间条排成「活动段 + 空闲段」的垂直布局。 */
export function layoutVertical(bars: Bar[], nowMin: number, opts: LayoutOpts = {}): Layout {
  const pxPerMin = opts.pxPerMin ?? 1.5;
  const gapPx = opts.gapPx ?? 22;
  const gapMin = opts.gapMin ?? 12;
  const maxHeight = opts.maxHeight ?? 1600;

  const valid = bars
    .filter((b) => Number.isFinite(b.start) && Number.isFinite(b.end))
    .map((b) => ({ ...b, end: Math.max(b.end, b.start + 0.2) }))
    .sort((a, b) => a.start - b.start || a.end - b.end);

  const groups: Bar[][] = [];
  let cur: Bar[] = [];
  let curEnd = -Infinity;
  for (const b of valid) {
    if (!cur.length || b.start - curEnd < gapMin) {
      cur.push(b);
      curEnd = Math.max(curEnd, b.end);
    } else {
      groups.push(cur);
      cur = [b];
      curEnd = b.end;
    }
  }
  if (cur.length) groups.push(cur);

  const summary: Record<BarState, number> = { ok: 0, fail: 0, abort: 0, skip: 0, run: 0, plan: 0, missing: 0 };
  for (const b of valid) summary[b.st] += 1;

  const lead = valid.length && valid[0].start >= gapMin ? valid[0].start : 0;
  const lastGroup = groups.length ? groups[groups.length - 1] : null;
  const lastEndMin = lastGroup ? lastGroup[lastGroup.length - 1].end : 0;
  const trailingIdle = lastGroup && nowMin - lastEndMin >= gapMin && nowMin > 0 ? 1 : 0;
  const activeMin = groups.reduce((n, g) => n + (g[g.length - 1].end - g[0].start), 0);
  const idleCount = Math.max(0, groups.length - 1) + (lead ? 1 : 0) + trailingIdle;
  let scale = pxPerMin;
  const rawTotal = activeMin * scale + idleCount * gapPx;
  if (rawTotal > maxHeight) scale = Math.max(0.35, (maxHeight - idleCount * gapPx) / Math.max(1, activeMin));

  const segs: Seg[] = [];
  let y = 0;

  if (valid.length && lead) {
    segs.push({ kind: 'idle', from: 0, to: lead, y, h: gapPx });
    y += gapPx;
  }

  for (const g of groups) {
    const start = g[0].start;
    const end = g[g.length - 1].end;
    const h = Math.max(10, (end - start) * scale);

    // 泳道：同段内时间重叠的条并排
    const lanes: Bar[][] = [];
    for (const b of g) {
      let placed = false;
      for (const lane of lanes) {
        const last = lane[lane.length - 1];
        if (b.start >= last.end - 0.01) { lane.push(b); placed = true; break; }
      }
      if (!placed) lanes.push([b]);
    }
    const laneOf = new Map<Bar, number>();
    lanes.forEach((lane, i) => lane.forEach((b) => laneOf.set(b, i)));

    const boxes: BarBox[] = g.map((b) => ({
      bar: b,
      y: Math.max(0, (b.start - start) * scale),
      h: Math.max(3, (b.end - b.start) * scale),
      lane: laneOf.get(b) || 0,
      lanes: lanes.length,
      showLabel: true,
    }));
    // 标签防重叠：相邻 <13px 的只保留第一个（信息不丢，hover/点击照旧）
    let lastLabelY = -Infinity;
    for (const box of [...boxes].sort((a, b) => a.y - b.y)) {
      box.showLabel = box.y - lastLabelY >= 13;
      if (box.showLabel) lastLabelY = box.y;
    }

    const ticks: Array<{ y: number; label: string }> = [{ y: 0, label: hhmm(start) }];
    if (h > 180) {
      for (let m = Math.ceil(start / 60) * 60; m < end; m += 60) {
        if (m > start + 1) ticks.push({ y: (m - start) * scale, label: hhmm(m) });
      }
    }
    if (end - start > 30) ticks.push({ y: h, label: hhmm(end) });

    segs.push({ kind: 'active', start, end, y, h, bars: boxes, ticks });
    y += h;
  }

  // 尾部空档（到现在）
  if (valid.length) {
    const lastEnd = groups[groups.length - 1][groups[groups.length - 1].length - 1].end;
    if (nowMin - lastEnd >= gapMin) {
      segs.push({ kind: 'idle', from: lastEnd, to: nowMin, y, h: gapPx });
      y += gapPx;
    }
  }

  let nowY: number | null = null;
  for (const s of segs) {
    if (s.kind === 'active' && nowMin >= s.start && nowMin <= s.end) {
      nowY = s.y + (nowMin - s.start) * scale;
      break;
    }
    if (s.kind === 'idle' && nowMin >= s.from && nowMin <= s.to) {
      nowY = s.y + s.h / 2;
      break;
    }
  }

  return { segs, totalH: y, scale, nowY, summary };
}

export function fmtGap(from: number, to: number): string {
  const m = Math.max(0, Math.round(to - from));
  if (m >= 60) {
    const h = Math.floor(m / 60), r = m % 60;
    return r ? `${h}h${pad2(r)}m` : `${h}h`;
  }
  return `${m}m`;
}
