/**
 * FormSchema 前端模型（UI-SPEC §4.5 / 契约 §7）。
 *
 * 渲染器只需认识这 5 种 widget（OAS 原始 7 种已在 gateway 侧归一化）：
 *   switch | select | number | text | time
 *
 * 与纯 UI 状态分开：这里只放可单测的纯函数。
 */

export interface SchemaOption {
  value: unknown;
  label: string;
}

export interface SchemaItem {
  key: string;            // "分组.字段"，提交时用这个路径
  label: string;
  type: 'switch' | 'select' | 'number' | 'text' | 'time';
  value: unknown;
  options?: SchemaOption[];
  unit?: string;
  help?: string;
  depends_on?: Record<string, unknown>;
  requires_restart?: boolean;
  presets?: Record<string, unknown>;
  disabled?: boolean;
  validate?: { min?: number; max?: number; message?: string };
}

export interface SchemaGroup {
  id: string;
  name: string;
  order: number;
  /** 后端标记「默认展开」（目前只有「常用」组） */
  defaultOpen?: boolean;
  items: SchemaItem[];
}

export interface FormSchema {
  rev: string;
  groups: SchemaGroup[];
}

/** 扁平化 key -> item */
export function flatten(groups: SchemaGroup[]): Record<string, SchemaItem> {
  const out: Record<string, SchemaItem> = {};
  for (const g of groups) for (const it of g.items) out[it.key] = it;
  return out;
}

/**
 * depends_on 求值：所有条件都满足才启用。
 *
 * 用**置灰**而不是隐藏（UI-SPEC §4.5：「隐藏会让用户以为功能消失」）。
 */
export function isEnabled(item: SchemaItem, values: Record<string, unknown>): boolean {
  const dep = item.depends_on;
  if (!dep) return true;
  for (const [k, want] of Object.entries(dep)) {
    if (values[k] !== want) return false;
  }
  return true;
}

/** 就地校验：返回错误文案或 null。不阻塞其他参数编辑。 */
export function validateItem(item: SchemaItem, v: unknown): string | null {
  if (item.type === 'number') {
    const n = typeof v === 'number' ? v : Number(v);
    if (v === '' || v === null || v === undefined) return '不能为空';
    if (Number.isNaN(n)) return item.validate?.message ?? '请输入数字';
    if (item.validate?.min !== undefined && n < item.validate.min) {
      return item.validate.message ?? `不能小于 ${item.validate.min}`;
    }
    if (item.validate?.max !== undefined && n > item.validate.max) {
      return item.validate.message ?? `不能大于 ${item.validate.max}`;
    }
    return null;
  }
  if (item.type === 'time') {
    const s = String(v ?? '').trim();
    if (!s) return '不能为空';
    // OAS 的三种时间都放行：date_time "YYYY-MM-DD HH:MM:SS"、
    // time "HH:MM:SS"、以及前端以前支持的 "HH:MM"
    if (!/^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}$/.test(s) && !/^\d{2}:\d{2}(:\d{2})?$/.test(s)) {
      return item.validate?.message ?? '格式：YYYY-MM-DD HH:MM:SS';
    }
    return null;
  }
  if (item.type === 'select') {
    const opts = item.options ?? [];
    if (!opts.length) return null;
    // 注意：上游存在「默认值不在 option 列表里」的数据
    // （如 Event.Campaign.Event 的 value=campaign_main 而 option=[campaign_main] 由
    //  override 注入）。校验只应拦住**用户改出来的**非法值，不能因为上游数据
    //  就把整页标红、卡住保存。
    if (opts.some((o) => o.value === v || String(o.value) === String(v))) return null;
    if (String(v) === String(item.value)) return null;   // 原值放行
    return '不在可选范围内';
  }
  return null;
}

export interface PendingChange {
  key: string;
  from: unknown;
  to: unknown;
  requiresRestart: boolean;
}

/**
 * 计算待提交改动。
 *
 * 契约的分层：
 * - 即时生效的改动 → `applied`
 * - requires_restart 的改动 → 进批次条，**"稍后"不清空**，切账号回来还在
 */
export function diffPending(
  items: Record<string, SchemaItem>,
  baseline: Record<string, unknown>,
  draft: Record<string, unknown>,
): PendingChange[] {
  const out: PendingChange[] = [];
  for (const [key, it] of Object.entries(items)) {
    const from = baseline[key];
    const to = draft[key];
    if (JSON.stringify(from) === JSON.stringify(to)) continue;
    out.push({ key, from, to, requiresRestart: !!it.requires_restart });
  }
  return out;
}

/** 预设套用：返回 {key: value}。整体撤销由调用方快照回滚。 */
export function applyPreset(
  items: Record<string, SchemaItem>,
  presetName: string,
): Record<string, unknown> {
  const out: Record<string, unknown> = {};
  for (const [key, it] of Object.entries(items)) {
    const p = it.presets;
    if (p && Object.prototype.hasOwnProperty.call(p, presetName)) {
      out[key] = p[presetName];
    }
  }
  return out;
}

/** 所有可用预设名（出现过的并集） */
export function presetNames(items: Record<string, SchemaItem>): string[] {
  const set = new Set<string>();
  for (const it of Object.values(items)) {
    if (it.presets) for (const n of Object.keys(it.presets)) set.add(n);
  }
  return [...set];
}

/** 搜索：命中 key/label/help，返回高亮分组（临时展开） */
export function matchItems(
  groups: SchemaGroup[],
  q: string,
): { groupId: string; keys: string[] }[] {
  const query = q.trim().toLowerCase();
  if (!query) return [];
  const out: { groupId: string; keys: string[] }[] = [];
  for (const g of groups) {
    const keys = g.items
      .filter(
        (it) =>
          it.key.toLowerCase().includes(query) ||
          it.label.toLowerCase().includes(query) ||
          (it.help ?? '').toLowerCase().includes(query),
      )
      .map((it) => it.key);
    if (keys.length) out.push({ groupId: g.id, keys });
  }
  return out;
}
