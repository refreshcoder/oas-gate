/**
 * 通知中心的数据模型（UI-SPEC §2.2）。
 *
 * 规则：
 * - 抽屉只装「需要你决策的事」，不装进度
 * - 同一 `error.code`（+账号）24h 内聚合为 ×N，不刷屏
 * - 已读/未读只用小圆点区分
 * - 一条通知最多 3 个动作，第一个是推荐动作
 */

export interface NotifAction {
  id: string;
  label: string;
  /** 推荐动作用绿底 */
  primary?: boolean;
}

export interface Notification {
  id: string;
  acc: string;
  accName: string;
  title: string;
  body: string;
  /** "13:18" / "昨天 21:12" */
  when: string;
  read: boolean;
  /** 聚合次数 */
  count: number;
  /** 自动修复渠道/结果（后端 error.repair 聚合） */
  repair?: { channel: string; status: string; detail?: string; at?: string };
  actions: NotifAction[];
  code: string;
  lastAt: number;
}

/** 错误码 -> 人话标题与动作（对照 event-contract.md §2） */
const PRESET: Record<string, { title: string; actions: NotifAction[] }> = {
  EMULATOR_UNREACHABLE: {
    title: '模拟器未响应',
    actions: [
      { id: 'reconnect', label: '重连', primary: true },
      { id: 'skip', label: '跳过' },
      { id: 'view_screenshot', label: '查看' },
    ],
  },
  GAME_CRASHED: {
    title: '游戏崩溃',
    actions: [
      { id: 'restart_game', label: '重启游戏', primary: true },
      { id: 'restart_emulator', label: '重启模拟器' },
      { id: 'view_screenshot', label: '查看' },
    ],
  },
  UNKNOWN_SCREEN: {
    title: '卡在未知界面',
    actions: [
      { id: 'view_screenshot', label: '看截图', primary: true },
      { id: 'skip', label: '跳过' },
      { id: 'rescan', label: '重新扫描' },
    ],
  },
  RESOURCE_EMPTY: {
    title: '资源耗尽',
    actions: [
      { id: 'stop_today', label: '今天停用', primary: true },
      { id: 'switch_routine', label: '换方案' },
    ],
  },
  NETWORK: {
    title: '网络异常',
    actions: [
      { id: 'retry', label: '重试', primary: true },
      { id: 'later', label: '稍后' },
    ],
  },
  // 错误码（不是状态值）：引擎主动要求人工介入
  HUMAN_TAKEOVER: {
    title: '需要人工处理',
    actions: [
      { id: 'view_screenshot', label: '看截图', primary: true },
      { id: 'resume', label: '继续' },
      { id: 'skip', label: '跳过' },
    ],
  },
  CONFIG_INVALID: {
    title: '配置不合法',
    actions: [
      { id: 'open_config', label: '打开配置', primary: true },
      { id: 'use_recommended', label: '用推荐值' },
    ],
  },
};

export function presetFor(code: string): { title: string; actions: NotifAction[] } {
  return (
    PRESET[code] ?? {
      title: '引擎报告了问题',
      actions: [{ id: 'view_screenshot', label: '查看', primary: true }],
    }
  );
}

export function clockOf(d: Date): string {
  return `${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}`;
}

/** 相对时间文案：优先「还有 4 分钟」风格，退回时间 */
export function whenText(ts: number, now = Date.now()): string {
  const diff = now - ts;
  const min = Math.floor(diff / 60000);
  if (min < 1) return '刚刚';
  if (min < 60) return `${min} 分钟前`;
  const d = new Date(ts);
  const isToday = new Date(now).toDateString() === d.toDateString();
  return isToday ? clockOf(d) : `昨天 ${clockOf(d)}`;
}

export interface UpsertInput {
  acc: string;
  accName: string;
  code: string;
  hint?: string;
  ts?: number;
}

/**
 * 插入或聚合一条通知。同账号 + 同 code 在 24h 内合并，count++。
 * 返回新的通知数组（不修改入参）。
 */
export function upsertNotification(
  list: Notification[],
  input: UpsertInput,
  now = Date.now(),
): Notification[] {
  const ts = input.ts ?? now;
  const TTL = 24 * 3600 * 1000;
  const key = `${input.acc}:${input.code}`;
  const idx = list.findIndex((n) => `${n.acc}:${n.code}` === key && now - n.lastAt < TTL);

  if (idx !== -1) {
    const cur = list[idx];
    const merged: Notification = {
      ...cur,
      count: cur.count + 1,
      lastAt: ts,
      when: whenText(ts, now),
      // 新的错误让旧通知重新变为未读——用户需要重新注意
      read: false,
      body: input.hint || cur.body,
    };
    return [merged, ...list.filter((_, i) => i !== idx)];
  }

  const preset = presetFor(input.code);
  const n: Notification = {
    id: `${key}:${ts}`,
    acc: input.acc,
    accName: input.accName,
    code: input.code,
    title: `${input.accName} ${preset.title}`,
    body: input.hint || '',
    when: whenText(ts, now),
    read: false,
    count: 1,
    repair: undefined,
    actions: preset.actions,
    lastAt: ts,
  };
  return [n, ...list].slice(0, 100);
}

export function markAllRead(list: Notification[]): Notification[] {
  return list.map((n) => (n.read ? n : { ...n, read: true }));
}

export function unreadCount(list: Notification[]): number {
  return list.reduce((acc, n) => acc + (n.read ? 0 : 1), 0);
}

/** 处理完的通知从抽屉移除（自动归档） */
export function dismiss(list: Notification[], id: string): Notification[] {
  return list.filter((n) => n.id !== id);
}


/** 服务端通知视图 -> 前端 Notification（id 用 `acc:code` 与后端一致） */
export function fromServer(items: any[]): Notification[] {
  return (items ?? []).map((i) => ({
    id: i.id,
    acc: i.acc,
    accName: i.accName ?? i.acc,
    title: PRESET[i.code]?.title ?? '需要处理',
    body: i.hint || '',
    when: whenText(i.last_at ? Date.parse(i.last_at) || Date.now() : Date.now()),
    read: !!i.read,
    count: i.count ?? 1,
    actions: PRESET[i.code]?.actions ?? [{ id: 'view_screenshot', label: '看截图' }],
    repair: i.repair || undefined,
    code: i.code,
  }));
}


/**
 * 处方卡片的按钮：**以事件里的 actions[] 为准**，标签从 PRESETS 查。
 *
 * 之前界面写死「重连模拟器 / 跳过该实例」，不看候选动作 ——
 * 遇到 HUMAN_TAKEOVER（候选是 resume/skip）时，重连不适用被能力探测挡掉，
 * 结果只剩一个「看截图」按钮，用户没法「继续」也没法「跳过」。
 *
 * view_screenshot 单独处理：它是"看证据"不是"执行动作"，不请求 runAction。
 */
const ACTION_LABELS: Record<string, string> = {
  reconnect: '重连模拟器',
  open_emulator: '打开模拟器',
  restart_game: '重启游戏',
  restart_emulator: '重启模拟器',
  resume: '继续',
  retry: '重试',
  skip: '跳过本次',
  stop_today: '今天停用',
  view_screenshot: '看截图',
};

export function repairText(repair?: Notification['repair']): string {
  if (!repair) return '';
  const channel = repair.channel === 'adb_restart_game' ? 'ADB 重启游戏客户端'
    : repair.channel === 'oas_restart' ? 'OAS 单配置重启'
    : repair.channel || '自动修复';
  if (repair.status === 'fixed') return `已通过「${channel}」自动修复`;
  if (repair.status === 'failed') return `「${channel}」修复失败`;
  if (repair.status === 'repairing') return `正在通过「${channel}」修复…`;
  if (repair.status === 'verifying') return `已通过「${channel}」执行，正在观察是否恢复…`;
  return channel;
}


export function issueActions(
  code: string,
  actions: string[] | undefined,
  can: { control: boolean; screenshot: boolean },
): { id: string; label: string; primary: boolean; needsControl: boolean;
     enabled: boolean; why: string }[] {
  const raw = actions?.length ? actions : (PRESET[code]?.actions ?? []).map((a) => a.id);
  const out: ReturnType<typeof issueActions> = [];

  for (const id of raw) {
    const isShot = id === 'view_screenshot';

    // 截图能力缺失时直接不显示（没有路径可看，按钮点了必然 404）
    if (isShot && !can.screenshot) continue;

    // 其余动作都要启停引擎。**不隐藏**：用户需要知道"正常情况下该点哪个"，
    // 隐藏会让人以为没有这个选项。改为置灰 + 说明原因。
    const enabled = isShot ? true : can.control;
    out.push({
      id,
      label: ACTION_LABELS[id] ?? id,
      primary: !isShot && enabled && out.every((a) => !a.primary),
      needsControl: !isShot,
      enabled,
      why: enabled ? '' : '当前环境无法启停引擎（未配置可用的 OAS 解释器）',
    });
  }
  return out;
}
