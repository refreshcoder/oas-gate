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
  id?: string;
  task?: string;
  label?: string;
  result?: string;
  started_at?: string;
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
  /** 聚合了几次运行（默认 1） */
  count?: number;
  /** 实际运行总时长（聚合后是各次之和），分钟 */
  busy?: number;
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
      rid: r.id,
      count: 1,
      busy: Math.max(0, end - start),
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
      count: 1,
      busy: missing ? 6 : est.min,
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
          count: 1,
          busy: Math.max(1, nowMin - start),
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
  /** 1 分钟 = 多少 px（行高上限会被 maxRow 夹住） */
  pxPerMin?: number;
  /** 连续同任务间隔 < mergeGapMin 分钟合并成一行 */
  mergeGapMin?: number;
  /** 间隔 ≥ idleMin 分钟算「空闲」，压成一行 */
  idleMin?: number;
  /** 空闲行高度 */
  idleH?: number;
  /** 小空档固定占多少 px */
  smallGapPx?: number;
  /** 行高保底 / 上限 */
  minRow?: number;
  maxRow?: number;
  /** 行间距 */
  rowGap?: number;
}

const RANK: Record<BarState, number> = { fail: 6, abort: 5, missing: 4, run: 3, plan: 2, skip: 1, ok: 0 };
const worst = (a: BarState, b: BarState) => (RANK[b] > RANK[a] ? b : a);

/** 连续同任务合并（间隔 < mergeGapMin），减少行数、适配固定帧高。 */
export function mergeBars(bars: Bar[], mergeGapMin = 30): Bar[] {
  const out: Bar[] = [];
  for (const b of bars) {
    const prev = out[out.length - 1];
    const mergeable = prev
      && prev.raw === b.raw && prev.label === b.label
      && prev.st !== 'plan' && prev.st !== 'missing' && prev.st !== 'run'
      && b.st !== 'plan' && b.st !== 'missing' && b.st !== 'run'
      && b.start - prev.end < mergeGapMin;
    if (mergeable) {
      out[out.length - 1] = {
        ...prev,
        end: Math.max(prev.end, b.end),
        busy: (prev.busy ?? (prev.end - prev.start)) + (b.busy ?? (b.end - b.start)),
        count: (prev.count ?? 1) + 1,
        st: worst(prev.st, b.st),
        why: b.why ?? prev.why,
      };
    } else {
      out.push({ ...b, count: b.count ?? 1 });
    }
  }
  return out;
}

/** 行式垂直瀑布：每条任务一行，行高按时长（保底可读），空档折叠。 */
export function layoutVertical(bars: Bar[], nowMin: number, opts: LayoutOpts = {}): Layout {
  const scale = opts.pxPerMin ?? 3;
  const mergeGapMin = opts.mergeGapMin ?? 30;
  const idleMin = opts.idleMin ?? 30;
  const idleH = opts.idleH ?? 22;
  const smallGapPx = opts.smallGapPx ?? 8;
  // 固定行高：左侧时刻就是一条等距刻度尺（1 行 = 1 格）
  const minRow = opts.minRow ?? 22;
  const maxRow = opts.maxRow ?? 22;
  const rowGap = opts.rowGap ?? 2;

  const valid = (bars || [])
    .filter((b) => Number.isFinite(b.start) && Number.isFinite(b.end))
    .map((b) => ({ ...b, end: Math.max(b.end, b.start + 0.2) }))
    .sort((a, b) => a.start - b.start || a.end - b.end);

  const summary: Record<BarState, number> = { ok: 0, fail: 0, abort: 0, skip: 0, run: 0, plan: 0, missing: 0 };
  for (const b of valid) summary[b.st] += 1;

  const merged = mergeBars(valid, mergeGapMin);

  const rows: Row[] = [];
  let y = 0;
  let lastEnd = -Infinity;
  let nowY: number | null = null;

  const addIdle = (from: number, to: number) => {
    rows.push({ kind: 'idle', from, to, y, h: idleH });
    if (nowY === null && nowMin >= from && nowMin <= to) nowY = y + idleH / 2;
    y += idleH;
  };

  for (const b of merged) {
    const gap = lastEnd === -Infinity ? b.start : b.start - lastEnd;
    if (lastEnd === -Infinity) {
      if (gap >= idleMin) addIdle(0, b.start);
      else if (gap > 0) y += smallGapPx;
    } else if (gap >= idleMin) {
      addIdle(lastEnd, b.start);
    } else if (gap > 0) {
      y += smallGapPx;
    }

    const busy = Math.max(0.2, b.busy ?? (b.end - b.start));
    const h = Math.max(minRow, Math.min(busy * scale, maxRow));
    const stripH = Math.max(3, Math.min(h, busy * scale));

    rows.push({ kind: 'bar', bar: b, y, h, stripH });
    if (nowY === null && nowMin >= b.start && nowMin <= b.end) {
      nowY = y + Math.min(h, Math.max(2, (nowMin - b.start) * scale));
    }
    y += h + rowGap;
    lastEnd = Math.max(lastEnd, b.end);
  }

  if (lastEnd !== -Infinity && nowMin - lastEnd >= idleMin) addIdle(lastEnd, nowMin);

  return { rows, totalH: y, nowY, summary };
}

/**
 * 固定帧高：只保留可见行，返回需要裁掉的顶部偏移和隐藏行数。
 * 帧高固定时主页面不需要第二个滚动条；「展开全天」再回到自然高度。
 */
export function frameRows(lay: { rows: Array<{ y: number; h: number }>; totalH: number }, frameH: number): { offset: number; rows: any[]; hidden: number } {
  if (frameH <= 0 || lay.totalH <= frameH) return { offset: 0, rows: lay.rows, hidden: 0 };
  const offset = lay.totalH - frameH;
  const rows = lay.rows.filter((r) => r.y + r.h > offset);
  return { offset, rows, hidden: lay.rows.length - rows.length };
}

export function fmtGap(from: number, to: number): string {
  const m = Math.max(0, Math.round(to - from));
  if (m >= 60) {
    const h = Math.floor(m / 60), r = m % 60;
    return r ? `${h}h${pad2(r)}m` : `${h}h`;
  }
  return `${m}m`;
}


// ───────────────────────── 30 分钟槽位表（基轴等距刻度） ─────────────────────────

export interface SlotRow {
  kind: 'slot';
  /** 槽位起点/终点（当天分钟） */
  start: number;
  end: number;
  y: number;
  h: number;
  /** 起点落在这个槽位里的任务（可能多个） */
  bars: Bar[];
}

export interface SlotLayout {
  rows: SlotRow[];
  totalH: number;
  nowY: number | null;
  summary: Record<BarState, number>;
}

/**
 * 把一天切成等宽的 30 分钟槽位，左侧就是严格等距的刻度尺。
 *
 * 和行式布局的区别：这里 **不做空闲折叠、不做行高变化**，24h = 48 行；
 * 任务按「开始时刻」落进对应槽位，同一槽位多个任务并排成 chip。
 * 这样刻度一定等距，并且任务仍然可读（不按分钟比例画条）。
 */
export function layoutSlots(
  bars: Bar[],
  nowMin: number,
  opts: { slotMin?: number; slotH?: number } = {},
): SlotLayout {
  const slotMin = opts.slotMin ?? 30;
  const slotH = opts.slotH ?? 16;
  const count = Math.ceil(DAY_MIN / slotMin);

  const summary: Record<BarState, number> = { ok: 0, fail: 0, abort: 0, skip: 0, run: 0, plan: 0, missing: 0 };
  for (const b of bars || []) summary[b.st] += 1;

  const rows: SlotRow[] = [];
  for (let i = 0; i < count; i++) {
    rows.push({
      kind: 'slot',
      start: i * slotMin,
      end: Math.min(DAY_MIN, (i + 1) * slotMin),
      y: i * slotH,
      h: slotH,
      bars: [],
    });
  }

  const sorted = [...(bars || [])]
    .filter((b) => Number.isFinite(b.start))
    .sort((a, b) => a.start - b.start || a.end - b.end);
  for (const b of sorted) {
    const idx = Math.max(0, Math.min(count - 1, Math.floor(b.start / slotMin)));
    rows[idx].bars.push(b);
  }

  const idx = Math.max(0, Math.min(count - 1, Math.floor(nowMin / slotMin)));
  const nowY = idx * slotH + ((nowMin - idx * slotMin) / slotMin) * slotH;

  return { rows, totalH: count * slotH, nowY, summary };
}


// ───────────────────────── 1 小时刻度 + 按时长画高度 ─────────────────────────

export interface HourBar {
  bar: Bar;
  /** 相对本小时顶部的偏移（分钟 -> px，1 分钟 = 1px） */
  top: number;
  /** 条高 = 时长（分钟），跨小时的截断到本小时末尾 */
  h: number;
  lane: number;
  lanes: number;
  /** 右侧注释行的 top（和条对齐，重叠时向下让位） */
  labelTop: number;
  /** 注释放不下（超过本格高度） */
  hidden?: boolean;
}

export interface HourRow {
  kind: 'hour';
  hour: number;
  y: number;
  h: number;
  bars: HourBar[];
}

export interface HourLayout {
  rows: HourRow[];
  totalH: number;
  nowY: number | null;
  summary: Record<BarState, number>;
}

/**
 * 1 小时一格、每格 60px = 1 分钟 1px。
 *
 * 左侧是严格等距的小时刻度；任务在格内按真实分钟定位，
 * 条高就是时长（跨小时的部分截断到本格，完整时长写在旁边 chip 里）。
 */
export function layoutHours(
  bars: Bar[],
  nowMin: number,
  opts: { hourH?: number; maxLanes?: number } = {},
): HourLayout {
  const hourH = opts.hourH ?? 60;
  const maxLanes = opts.maxLanes ?? 3;

  const summary: Record<BarState, number> = { ok: 0, fail: 0, abort: 0, skip: 0, run: 0, plan: 0, missing: 0 };
  for (const b of bars || []) summary[b.st] += 1;

  const rows: HourRow[] = Array.from({ length: 24 }, (_, hour) => ({
    kind: 'hour' as const,
    hour,
    y: hour * hourH,
    h: hourH,
    bars: [],
  }));

  const sorted = [...(bars || [])]
    .filter((b) => Number.isFinite(b.start))
    .sort((a, b) => a.start - b.start || a.end - b.end);

  for (const b of sorted) {
    const hour = Math.max(0, Math.min(23, Math.floor(b.start / 60)));
    const row = rows[hour];
    const top = Math.max(0, Math.min(hourH - 2, b.start - hour * 60));
    const h = Math.max(4, Math.min(hourH - top, b.end - b.start));
    row.bars.push({ bar: b, top, h, lane: 0, lanes: 1, labelTop: top });
  }

  // 同小时内的重叠：最多 3 条泳道并排，放不下的共用最后一条
  for (const row of rows) {
    const lanes: Array<Array<{ top: number; h: number }>> = [];
    for (const it of row.bars) {
      let lane = lanes.findIndex((items) =>
        items.every((x) => it.top + it.h <= x.top + 0.01 || it.top >= x.top + x.h - 0.01));
      if (lane < 0) {
        if (lanes.length < maxLanes) { lane = lanes.length; lanes.push([]); }
        else lane = maxLanes - 1;
      }
      lanes[lane].push({ top: it.top, h: it.h });
      it.lane = lane;
    }
    const count = Math.max(1, lanes.length);
    for (const it of row.bars) it.lanes = count;

    // 注释行与条对齐，冲突时依次下移；放不下就标 hidden（显示 +N）
    const labelH = 13;
    let next = -labelH;
    for (const it of [...row.bars].sort((x, y) => x.top - y.top)) {
      const lt = Math.max(it.top, next + labelH);
      if (lt > hourH - labelH) { it.hidden = true; it.labelTop = hourH - labelH; }
      else { it.labelTop = lt; }
      next = it.labelTop;
    }
  }

  return { rows, totalH: 24 * hourH, nowY: Math.max(0, Math.min(24 * hourH, nowMin)), summary };
}


// ───────────────────── 按小时分组：一行一个任务（只表相对位置） ─────────────────────

export interface AgendaRow {
  kind: 'hour' | 'task';
  hour: number;
  y: number;
  h: number;
  bar?: Bar;
}

export interface AgendaLayout {
  rows: AgendaRow[];
  totalH: number;
  nowY: number | null;
  summary: Record<BarState, number>;
}

/**
 * 1 小时一刻度，格内任务一行一个，只表达「在这小时内的大致先后」，
 * 不再按分钟精确定位/按分钟数画高度。
 */
export function layoutAgenda(
  bars: Bar[],
  nowMin: number,
  opts: { hourH?: number; taskH?: number } = {},
): AgendaLayout {
  const hourH = opts.hourH ?? 18;
  const taskH = opts.taskH ?? 18;
  const summary: Record<BarState, number> = { ok: 0, fail: 0, abort: 0, skip: 0, run: 0, plan: 0, missing: 0 };
  for (const b of bars || []) summary[b.st] += 1;

  const byHour: Bar[][] = Array.from({ length: 24 }, () => []);
  for (const b of [...(bars || [])].filter((x) => Number.isFinite(x.start)).sort((a, b) => a.start - b.start)) {
    const h = Math.max(0, Math.min(23, Math.floor(b.start / 60)));
    byHour[h].push(b);
  }

  const rows: AgendaRow[] = [];
  let y = 0;
  let nowY: number | null = null;
  for (let hour = 0; hour < 24; hour++) {
    rows.push({ kind: 'hour', hour, y, h: hourH });
    if (Math.floor(nowMin / 60) === hour) nowY = y + hourH / 2;
    y += hourH;
    for (const b of byHour[hour]) {
      rows.push({ kind: 'task', hour, y, h: taskH, bar: b });
      y += taskH;
    }
  }
  return { rows, totalH: y, nowY, summary };
}
