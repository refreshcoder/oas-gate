/**
 * 时间轴窗口与分组逻辑（UI-SPEC §4.3）。
 *
 * 窗口只覆盖一天的一部分（默认 18h = 06:00–24:00）。窗口外的任务不画色块
 * （压成 1–2px 就看不见了），但要给出明确落点：
 *   - 今日但窗口之前（00:00–06:00）→ 右边缘溢出计数「今日凌晨 N 项」
 *   - 明日及以后（带 day 字段）      → 明细表按日期分组
 *   - 排队 / 无固定时间              → 明细表最上方「未定」组
 */

export const DAY = 1440;
export const DEFAULT_START = 360;   // 06:00

export type Slot = 'undetermined' | 'pastEarly' | 'inWindow' | 'future';

export interface Block {
  task: string;
  /** "HH:MM" */
  s: string;
  /**
   * 结束时刻。**可选且当前不使用**：OAS 只提供 next_run，不给时长，
   * 伪造结束时间会把估算伪装成精确值（见 UI-SPEC §12）。
   */
  e?: string;
  st: string;
  /** "明日" / "后天" 等；缺省表示今天 */
  day?: string;
  /** 排队/等待的首选预计时间，可能为空 */
  eta?: string;
}

export interface Grouped {
  undetermined: Block[];
  pastEarly: Block[];
  inWindow: Block[];
  future: Array<{ day: string; blocks: Block[] }>;
}

export function toMin(hhmm: string | undefined | null): number {
  if (!hhmm) return NaN;
  const m = /^(\d{1,2}):(\d{2})$/.exec(hhmm.trim());
  if (!m) return NaN;
  return Number(m[1]) * 60 + Number(m[2]);
}

/**
 * 计算窗口 [start, end)（分钟）。
 * span=18 → 固定 06:00–24:00；更小的 span 以 now 为中心，并夹在一天之内。
 */
export function windowFor(span: number, nowMin: number): [number, number] {
  const size = span * 60;
  if (span >= 18) return [DEFAULT_START, DEFAULT_START + size];
  let start = nowMin - size / 2;
  let end = start + size;
  if (start < 0) { start = 0; end = size; }
  if (end > DAY) { end = DAY; start = DAY - size; }
  return [start, end];
}

export function classify(blocks: Block[], win: [number, number]): Grouped {
  const [w0, w1] = win;
  const out: Grouped = { undetermined: [], pastEarly: [], inWindow: [], future: [] };
  const futureMap = new Map<string, Block[]>();

  for (const b of blocks) {
    const s = toMin(b.s);
    // 只有「排队」和「连时刻都没有」的才算未定。
    // `waiting` 必须留在轴上：OAS 上报的 waiting 项**带具体 next_run**（
    // 如 18:05 KekkaiUtilize / 19:03 Hunt），把它们当未定就能不上轴 ——
    // 之前就是这样，整个时间轴上只有 running 那一个点，看起来永远是空的。
    const undetermined = b.st === 'queued' || !Number.isFinite(s);
    if (undetermined) { out.undetermined.push(b); continue; }

    // 明确了非今天的，一律进「未来」分组
    if (b.day && b.day !== '今天') {
      const list = futureMap.get(b.day) ?? [];
      list.push(b);
      futureMap.set(b.day, list);
      continue;
    }
    if (s < w0) { out.pastEarly.push(b); continue; }
    if (s >= w1) {
      const list = futureMap.get('今日') ?? [];
      list.push(b);
      futureMap.set('今日', list);
      continue;
    }
    out.inWindow.push(b);
  }

  out.future = [...futureMap.entries()].map(([day, blocks]) => ({ day, blocks }));
  return out;
}

/** 色块在窗口内的百分比位置；越界会被夹到 0–100。 */
export function pct(min: number, win: [number, number]): number {
  const [w0, w1] = win;
  return Math.min(100, Math.max(0, ((min - w0) / (w1 - w0)) * 100));
}

/**
 * 某时刻是否落在窗口内。
 *
 * 为什么不能直接用 pct 判断：`pct()` 对结果做了 clamp 到 [0,100]，
 * 出窗时会返回 0 或 100（而非负数/超 100），所以 `pct(x,win) < 0` 永远为假 ——
 * 用 pct 判断"now 是否在窗外"是错的，now 线会被贴在边缘而不是隐藏。
 */
export function inWindow(min: number, win: [number, number]): boolean {
  return min >= win[0] && min <= win[1];
}

export function fmt(mins: number): string {
  // 1440 表示当日 24:00（窗口右端），不回绕到 00:00
  if (mins >= DAY) return '24:00';
  const h = Math.floor(mins / 60);
  const m = Math.round(mins % 60);
  return `${String(h).padStart(2, '0')}:${String(m).padStart(2, '0')}`;
}

export function statusText(st: string): string {
  return ({ ok: '完成', fail: '失败', running: '进行中', queued: '排队', waiting: '等待', planned: '计划' } as Record<string, string>)[st] ?? st;
}

export function statusClass(st: string): string {
  if (st === 'ok') return 'bg-[var(--green)]/20 text-[var(--green)]';
  if (st === 'fail') return 'bg-[var(--red)]/20 text-[var(--red)]';
  if (st === 'running') return 'bg-[var(--blue)]/20 text-[var(--blue)]';
  if (st === 'queued' || st === 'waiting') return 'bg-[var(--amber)]/20 text-[var(--amber)]';
  return 'bg-[var(--panel2)] text-[var(--dim2)]';
}

export function barClass(st: string): string {
  if (st === 'running') return 'bg-[var(--blue)]/70';
  if (st === 'ok') return 'bg-[var(--green)]/50';
  if (st === 'fail') return 'bg-[var(--red)]/60';
  if (st === 'queued' || st === 'waiting') return 'bg-[var(--amber)]/50';
  return 'bg-[var(--panel2)] border border-[var(--line2)]';
}

/**
 * 已执行的 task 点（来自 `GET /accounts/{id}/runs`）。
 *
 * 为什么需要：`acc.schedule` 只有引擎上报的**下次计划时刻**，跑过的任务一个都不在里面。
 * 于是时间轴上永远只有未来点，用户看不到「今天到底跑了什么、几点跑的、成没成」。
 *
 * 只收今天（时间轴标题就是「今天」）：把昨天 23:50 的 run 画到今天 23:50
 * 就是在擒谎，不如不画。
 */
export function runsToBlocks(
  runs: Array<{ task?: string; result?: string; at?: string }>,
  now = new Date(),
): Block[] {
  const y = now.getFullYear();
  const today = `${y}-${String(now.getMonth() + 1).padStart(2, '0')}-${String(now.getDate()).padStart(2, '0')}`;
  const out: Block[] = [];
  for (const r of runs) {
    const at = String(r.at || '');
    if (!at.startsWith(today)) continue;
    out.push({
      task: r.task || '—',
      s: at.slice(11, 16),
      st: r.result === 'fail' ? 'fail' : 'ok',
    });
  }
  return out;
}
