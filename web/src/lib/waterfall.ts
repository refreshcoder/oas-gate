/**
 * 垂直时间轴（waterfall）的数据模型与布局。
 *
 * 为什么是垂直：横向轴按宽度百分比映射，PC 和手机必然两套密度；
 * 垂直轴从上往下，宽度只影响标签放哪，两端共用同一套结构。
 *
 * 为什么不用「绝对时间比例」：单次任务常见 1–6 分钟，24h 等比下只有 1–9px 高，
 * 标签会叠成一团（v1 实测：12 段塞进 203px）。所以采用「行式瀑布」：
 *   - 每条任务占一行，行高 = max(16px, 时长×scale)，短任务保底 16px 可读；
 *   - ≥15 分钟的空档压成一行「空闲 2h13m」，空档以下的间隔按比例最多 24px；
 *   - 行与行永远不重叠，标签保证每行一个。
 * 代价是时间轴不是严格线性的（已经用「起止时刻 + 空闲真实时长」标注补偿）。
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

export interface BarRow {
  kind: 'bar';
  bar: Bar;
  y: number;
  /** 行高（保底 16px，保证标签可读） */
  h: number;
  /** 条的视觉高度（按时长缩放，短任务最低 3px） */
  stripH: number;
}

export interface IdleRow {
  kind: 'idle';
  from: number;
  to: number;
  y: number;
  h: number;
}

export type Row = BarRow | IdleRow;

export interface Layout {
  rows: Row[];
  totalH: number;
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

function sameTask(aRaw: string, aLabel: string, bRaw: string, bLabel: string): boolean {
  return aRaw === bRaw || aLabel === bLabel;
}

/** 把 runs / schedule / current 统一成时间条。 */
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

  for (const r of runs || []) {
    if (!r || !sameDay(r.at, day)) continue;
    const end = minuteOf(r.at);
    if (!Number.isFinite(end)) continue;
    const durMin = Math.max(0, Number(r.duration_s ?? 0) / 60);
    const start = Math.max(0, end - durMin);
    const raw = String(r.task || '—');
    const label = String(r.label || raw);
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

  for (const s of schedule || []) {
    if (!s) continue;
    if (s.day && s.day !== '今天') continue;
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
    // 已经跑过的计划点不再重复画（raw 或中文名任一匹配即可）
    const ran = out.some((b) => b.st !== 'plan' && sameTask(raw, label, b.raw, b.label) && b.end >= t - 30);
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
    if (sameDay(d.toISOString(), day)) {
      const start = Math.min(nowMin, Math.max(0, d.getHours() * 60 + d.getMinutes()));
      if (!out.some((b) => b.st === 'run' && sameTask(rawOf(b), labelOf(b), currentRaw, currentLabel) && Math.abs(b.start - start) < 1)) {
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

const rawOf = (b: Bar) => b.raw;
const labelOf = (b: Bar) => b.label;

interface LayoutOpts {
  /** 时长的像素比例（1 分钟 = 多少 px） */
  pxPerMin?: number;
  /** 间隔 ≥ gapMin 分钟算「空闲」，压成一行 */
  gapMin?: number;
  /** 空闲行高度 */
  idleH?: number;
  /** 空隙按比例最多占多少 px（不足 gapMin 的小空档） */
  maxGapPx?: number;
  /** 行高保底 */
  minRow?: number;
  /** 行间距 */
  rowGap?: number;
}

/** 行式垂直瀑布：每条任务一行，行高按时长（保底可读），空档折叠。 */
export function layoutVertical(bars: Bar[], nowMin: number, opts: LayoutOpts = {}): Layout {
  const scale = opts.pxPerMin ?? 3;
  const gapMin = opts.gapMin ?? 15;
  const idleH = opts.idleH ?? 34;
  const maxGapPx = opts.maxGapPx ?? 24;
  const minRow = opts.minRow ?? 16;
  const rowGap = opts.rowGap ?? 3;

  const valid = (bars || [])
    .filter((b) => Number.isFinite(b.start) && Number.isFinite(b.end))
    .map((b) => ({ ...b, end: Math.max(b.end, b.start + 0.2) }))
    .sort((a, b) => a.start - b.start || a.end - b.end);

  const summary: Record<BarState, number> = { ok: 0, fail: 0, abort: 0, skip: 0, run: 0, plan: 0, missing: 0 };
  for (const b of valid) summary[b.st] += 1;

  const rows: Row[] = [];
  let y = 0;
  let lastEnd = -Infinity;
  let nowY: number | null = null;

  const addIdle = (from: number, to: number) => {
    if (!(to > from)) return;
    rows.push({ kind: 'idle', from, to, y, h: idleH });
    if (nowY === null && nowMin >= from && nowMin <= to) nowY = y + idleH / 2;
    y += idleH;
  };

  for (const b of valid) {
    if (lastEnd === -Infinity) {
      if (b.start >= gapMin) addIdle(0, b.start);
    } else {
      const gap = b.start - lastEnd;
      if (gap >= gapMin) addIdle(lastEnd, b.start);
      else if (gap > 0) y += Math.min(maxGapPx, gap * scale);
    }

    const dur = Math.max(0.2, b.end - b.start);
    const h = Math.max(minRow, Math.min(dur * scale, 240));
    const stripH = Math.max(3, Math.min(h, dur * scale));

    rows.push({ kind: 'bar', bar: b, y, h, stripH });
    if (nowY === null && nowMin >= b.start && nowMin <= b.end) {
      nowY = y + Math.min(h, Math.max(2, (nowMin - b.start) * scale));
    }
    y += h + rowGap;
    lastEnd = Math.max(lastEnd, b.end);
  }

  if (lastEnd !== -Infinity && nowMin - lastEnd >= gapMin) addIdle(lastEnd, nowMin);

  return { rows, totalH: y, nowY, summary };
}

export function fmtGap(from: number, to: number): string {
  const m = Math.max(0, Math.round(to - from));
  if (m >= 60) {
    const h = Math.floor(m / 60), r = m % 60;
    return r ? `${h}h${pad2(r)}m` : `${h}h`;
  }
  return `${m}m`;
}
