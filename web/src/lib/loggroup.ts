/**
 * 日志按任务分组（UI-SPEC §4.4）。
 *
 * 为什么需要：排障时用户想知道的是「Orochi 这个任务跑了多久、报了几次错」，
 * 而不是"13:18:55 有一条 INFO"。按时间流水看，同一任务的日志被其他任务打断，
 * 需要自己拼。
 *
 * 分组视图把同一任务的日志聚合，给出**条数 / 错误数 / 时间跨度**，
 * 点开才看细节。
 */

export interface LogLine {
  t: string;
  lv: string;
  text: string;
  task: string;
  task_label?: string;
  rep?: number;
}

export interface LogGroup {
  task: string;
  /** 中文展示名（task_label），没有就退回 raw */
  label: string;
  lines: LogLine[];
  /** 该任务下的日志条数（含 rep 展开） */
  count: number;
  errors: number;
  warns: number;
  /** 首末时间（HH:MM:SS 字符串，直接用日志里的） */
  first: string;
  last: string;
}

/** 把日志行按 task 聚合，保持任务首次出现的顺序。 */
export function groupByTask(lines: LogLine[]): LogGroup[] {
  const map = new Map<string, LogGroup>();
  const order: string[] = [];

  for (const l of lines) {
    // 没有任务名的日志（引擎启动、调度器消息）归到「系统」
    const task = (l.task || '').trim() || '系统';
    const label = (l.task_label || '').trim() || (task === '系统' ? '系统' : task);
    let g = map.get(task);
    if (!g) {
      g = { task, label, lines: [], count: 0, errors: 0, warns: 0, first: l.t, last: l.t };
      map.set(task, g);
      order.push(task);
    }
    g.lines.push(l);
    g.count += l.rep && l.rep > 1 ? l.rep : 1;
    const lv = (l.lv || '').toLowerCase();
    if (lv === 'error' || lv === 'critical') g.errors += 1;
    else if (lv === 'warn' || lv === 'warning') g.warns += 1;
    g.last = l.t;
  }

  return order.map((k) => map.get(k)!);
}

/** 分组排序：有错误的排前面（排障优先），同状态按日志条数降序。 */
export function sortGroups(groups: LogGroup[]): LogGroup[] {
  return [...groups].sort((a, b) => {
    if (a.errors !== b.errors) return b.errors - a.errors;
    if (a.warns !== b.warns) return b.warns - a.warns;
    return b.count - a.count;
  });
}
