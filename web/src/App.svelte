<script lang="ts">
  import { STATE_TEXT } from './lib/types';
  import type { Account } from './lib/types';
  import type { DisplayState, RunDetail } from './lib/types';
  import { displayState } from './lib/status';
  import { createStream } from './lib/events.svelte';
  import { commands, API_BASE } from './lib/commands';
  import { onMount } from 'svelte';
  import { AlertTriangle, ArrowRight, Bell, ChevronDown, ChevronRight, History, Link2, ListChecks, Monitor, Pause, PauseCircle, Play, PlayCircle, Plus, ScrollText, SlidersHorizontal, X } from '@lucide/svelte';
  import CommandPalette, { type Cmd } from './components/CommandPalette.svelte';
  import NotifDrawer from './components/NotifDrawer.svelte';
  import ShortcutSheet from './components/ShortcutSheet.svelte';
  import ConfigPanel from './components/ConfigPanel.svelte';
  import HistoryPanel from './components/HistoryPanel.svelte';
  import ScreenshotViewer from './components/ScreenshotViewer.svelte';
  import DebugPanel from './components/DebugPanel.svelte';
  import AiPanel from './components/AiPanel.svelte';
  import StatusIcon from './components/StatusIcon.svelte';
  import TimelineWaterfall from './components/TimelineWaterfall.svelte';
  import TaskDetail from './components/TaskDetail.svelte';
  import ServicePanel from './components/ServicePanel.svelte';
  import RunnerPanel from './components/RunnerPanel.svelte';
  import TaskManager from './components/TaskManager.svelte';
  import HandlingBar from './components/HandlingBar.svelte';
  import ErrorTrace from './components/ErrorTrace.svelte';
  import type { AiStatus } from './lib/types';
  import Wizard from './components/Wizard.svelte';
  import { isTypingTarget, modKey } from './lib/keys';
  import { groupByTask, sortGroups } from './lib/loggroup';
  import {
    upsertNotification, markAllRead, dismiss, whenText,
    type Notification,
  } from './lib/notifications';
  import './app.css';

  let routeState = $state<{name:string;id?:string;tab?:string}>({name:'wall'});

  function route() { return routeState; }

  function parseHash(h:string) {
    // 浏览器会把中文账号名写成 %E5...；不 decode 就会查不到账号，详情页空白。
    const parts = h.replace(/^#\/?/, '').split('/').filter(Boolean).map((p) => {
      try { return decodeURIComponent(p); } catch { return p; }
    });
    if (parts[0] === 'a' && parts[1]) return { name: 'account', id: parts[1], tab: parts[2] || 'overview' };
    if (parts[0] === 'wizard') return { name: 'wizard' };
    return { name: 'wall' };
  }

  // init from hash
  try { routeState = parseHash(location.hash || '#/wall'); } catch {}
  window.addEventListener('hashchange', () => { try { routeState = parseHash(location.hash || '#/wall'); } catch {} });
  const r = $derived(route());
  const acc = $derived<Account | undefined>(accounts.find(a => a.id === (r.name === 'account' ? r.id : '')));

  /** 今日成功率：与后端 history.daily_stats 同口径 ok/(ok+fail)，不把 skip 算失败。 */
  /** stats.avg 是秒数字符串（如 "154"）；格式化成 2m34s，避免界面出现裸数字。 */
  function fmtAvg(v?: string | number): string {
    if (v === undefined || v === null || v === '' || v === '—') return '—';
    const s = Number(v);
    if (!Number.isFinite(s)) return String(v);
    if (s < 60) return `${Math.round(s)}s`;
    const m = Math.floor(s / 60), r = Math.round(s % 60);
    return r ? `${m}m${String(r).padStart(2, '0')}s` : `${m}m`;
  }

  function healthColor(st: string): string {
    if (st === 'ok') return 'text-[var(--green)]';
    if (st === 'warn') return 'text-[var(--amber)]';
    if (st === 'fail' || st === 'error') return 'text-[var(--red)]';
    return 'text-[var(--dim2)]';
  }

  function accStatsRate(a: Account): number | null {
    const ok = a.stats?.ok ?? 0, fail = a.stats?.fail ?? 0;
    return ok + fail > 0 ? Math.round((ok / (ok + fail)) * 1000) / 10 : null;
  }

  /** 正在等待服务端确认的账号（按钮 loading 用） */
  let pending = $state<Record<string, string>>({});
  /** 已受理、等待 action.result 的动作 */
  let actionWatch = $state<Record<string, { at: number; label: string }>>({});

  function setPending(id: string, label: string | null) {
    if (label === null) { const { [id]: _, ...rest } = pending; pending = rest; }
    else pending = { ...pending, [id]: label };
  }

  async function runStart(id: string, name: string) {
    if (!stream.writable) return;
    setPending(id, '启动中…');
    const res = await commands.start(id);
    setPending(id, null);
    if (!res.ok) {
      if (res.code === 'ALREADY_RUNNING') showToast(`${name} 已在运行`);
      else showToast(`${name} 启动失败：${res.message}`);
      return;
    }
    // 不本地改状态——等 state.changed 事件落地
    showToast(`${name} 启动中…`);
  }

  async function runStop(id: string, name: string) {
    if (!stream.writable) return;
    setPending(id, '停止中…');
    const res = await commands.stop(id);
    setPending(id, null);
    if (!res.ok) {
      if (res.code === 'NOT_RUNNING') showToast(`${name} 当前没有在运行`);
      else showToast(`${name} 停止失败：${res.message}`);
      return;
    }
    showToast(`${name} 停止中…`);
  }

  async function toggleInteraction(a: Account) {
    const paused = !a.interaction_paused;
    try {
      const r = await fetch(`${API_BASE}/api/accounts/${encodeURIComponent(a.id)}/interaction`, {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ paused }),
      });
      const d = await r.json().catch(() => ({}));
      if (!r.ok) throw new Error(d?.detail?.message || `HTTP ${r.status}`);
      showToast(paused ? `${a.name} 已暂停 OASGate 交互` : `${a.name} 已恢复 OASGate 交互`);
    } catch (e: any) { showToast(`切换交互状态失败：${e?.message ?? e}`); }
  }

  async function runAction(id: string, name: string, act: string, label: string) {
    if (!stream.writable) return;
    setPending(id, label + '…');
    const res = await commands.action(id, act);
    if (!res.ok) {
      setPending(id, null);
      showToast(`${name} ${label}失败：${res.message}`);
      return;
    }
    // 受理 ≠ 执行：gateway 对做不到的动作会返回 executed:false 并给原因
    const executed = res.receipt?.executed;
    if (executed === false) {
      setPending(id, null);
      showToast(res.receipt?.message || `${label}：该动作无法由后台执行`);
      return;
    }
    if (res.receipt?.deduped) {
      setPending(id, null);
      showToast(`${label}：10 秒内已提交过，已忽略`);
      return;
    }
    // 保持 loading，等 action.result 给出真实结论
    actionWatch = { ...actionWatch, [id]: { at: Date.now(), label } };
  }

  function startAll() {
    if (!stream.writable) return;
    const targets = accounts.filter(a => a.state !== 'RUNNING' && a.state !== 'PREPARING' && a.state !== 'NEEDS_HUMAN');
    if (!targets.length) { showToast('没有可启动的账号'); return; }
    targets.forEach(a => runStart(a.id, a.name));
    showToast(`已提交 ${targets.length} 个启动请求`);
  }

  function pauseAll() {
    if (!stream.writable) return;
    const targets = accounts.filter(a => a.state === 'RUNNING' || a.state === 'PREPARING' || a.state === 'QUEUED');
    if (!targets.length) { showToast('没有运行中的账号'); return; }
    targets.forEach(a => runStop(a.id, a.name));
    showToast(`已提交 ${targets.length} 个停止请求`);
  }

  // 兜底：gateway 若是旧版本/异常不发 action.result，别让按钮一直转
  $effect(() => {
    const now = Date.now();
    const stale = Object.entries(actionWatch).filter(([, v]) => now - v.at > 25000);
    if (stale.length) {
      for (const [id, v] of stale) {
        setPending(id, null);
        showToast(`${v.label}：等待结果超时，请查看账号状态`);
      }
      actionWatch = Object.fromEntries(
        Object.entries(actionWatch).filter(([, v]) => now - v.at <= 25000),
      );
    }
  });

  function toggleAccount() {
    if (!acc) return;
    if (acc.state === 'RUNNING' || acc.state === 'PREPARING' || acc.state === 'QUEUED') runStop(acc.id, acc.name);
    else runStart(acc.id, acc.name);
  }

  function reconnectAccount(id: string, name: string) {
    runAction(id, name, 'reconnect', '重连');
  }

  function skipAccount() {
    if (!acc) return;
    runAction(acc.id, acc.name, 'skip', '跳过');
  }

  const isPending = (id: string) => pending[id] ?? null;

  // ── 浮层（命令面板 / 通知 / 快捷键表）──
  let paletteOpen = $state(false);
  let notifOpen = $state(false);
  let shortcutsOpen = $state(false);
  /** 截图查看器：{aid, span} 或 null */
  let shotView = $state<{ aid: string; span: string | null } | null>(null);
  /** 调试面板（⌘⇧D），不进菜单 */
  let debugOpen = $state(false);
  let aiOpen = $state(false);
  let aiStatus = $state<AiStatus | null>(null);
  let learningUi = $state<string | null>(null);

  async function refreshAiStatus() {
    try {
      const r = await fetch(`${API_BASE}/api/ai`);
      if (r.ok) aiStatus = await r.json();
    } catch { /* 离线时保持上一次状态 */ }
  }

  function openScreenshot(aid: string, span: string | null = null) {
    shotView = { aid, span };
  }
  /** 关闭浮层后把焦点还给原来的元素（不做"焦点丢失"） */
  let restoreFocusTo: HTMLElement | null = null;

  function openPalette() {
    restoreFocusTo = document.activeElement as HTMLElement | null;
    // 浮层互斥：同时只留一个，避免叠在一起
    notifOpen = false;
    shortcutsOpen = false;
    paletteOpen = true;
  }

  function openNotifications() {
    paletteOpen = false;
    shortcutsOpen = false;
    notifOpen = true;
    notifications = markAllRead(notifications);
    // 已读状态回写服务端，否则刷新后又变回未读
    void markServerRead(notifications.map((n) => n.id));
  }

  async function markServerRead(ids: string[]) {
    if (!ids.length) return;
    try {
      await fetch(`${API_BASE}/api/notifications/read`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ ids }),
      });
    } catch { /* 离线时忽略，下次打开再试 */ }
  }

  /** 从服务端拉通知（已读/聚合状态持久化在那里） */
  async function loadNotifications() {
    try {
      const r = await fetch(`${API_BASE}/api/notifications`);
      if (!r.ok) return;
      const d = await r.json();
      const names = new Map(accounts.map((a) => [a.id, a.name]));
      notifications = fromServer(d.items ?? []).map((n) => ({
        ...n,
        accName: names.get(n.acc) ?? n.accName,
      }));
    } catch { /* 离线保持现状 */ }
  }
  function closePalette() {
    paletteOpen = false;
    restoreFocusTo?.focus?.();
    restoreFocusTo = null;
  }

  // ── 通知：以 error 事件为源，按 code 聚合 ──
  let notifications = $state<Notification[]>([]);
  let handledErrKeys = $state<Set<string>>(new Set());

  const unread = $derived(notifications.reduce((n, x) => n + (x.read ? 0 : 1), 0));

  // 启动后拉一次持久化通知（刷新页面也能恢复已读/聚合状态）
  let notifLoaded = $state(false);
  $effect(() => {
    if (stream.loaded && !notifLoaded) {
      notifLoaded = true;
      void loadNotifications();
    }
  });

  $effect(() => {
    // 自动修复完成/失败后，通知里的「修复渠道」要即时刷新。
    if (stream.repairEvents.length) void loadNotifications();
  });

  $effect(() => {
    // stream 里的错误事件流（liveLines 只收 log；这里用 actionResults 之外的通道）
    const errs = stream.errorEvents;
    if (!errs.length) return;
    const e = errs[0];
    const key = `${e.acc}:${e.code}:${e.seq}`;
    if (handledErrKeys.has(key)) return;
    handledErrKeys = new Set([...handledErrKeys, key].slice(-200));
    const accName = accounts.find((a) => a.id === e.acc)?.name ?? e.acc;
    notifications = upsertNotification(notifications, {
      acc: e.acc, accName, code: e.code, hint: e.hint,
    });
  });

  /** 点通知标题：回到账号概览并把处方卡高亮 2.5s（日志在处方卡里一键可达） */
  let flashAcc = $state<string | null>(null);
  let flashTimer: any = null;
  function flashIssue(accId: string) {
    flashAcc = accId;
    if (flashTimer) clearTimeout(flashTimer);
    flashTimer = setTimeout(() => (flashAcc = null), 2500);
  }

  function openNotifFor(n: Notification) {
    notifOpen = false;
    go(`#/a/${n.acc}/overview`);
    flashIssue(n.acc);
  }

  async function notifAct(n: Notification, actionId: string) {
    if (actionId === 'view_screenshot') {
      // 查看证据 ≠ 执行动作：直接开查看器，不发 POST /actions
      notifOpen = false;
      openScreenshot(n.acc);
      return;
    }
    await runAction(n.acc, n.accName, actionId, n.title);
    notifications = dismiss(notifications, n.id);
    void fetch(`${API_BASE}/api/notifications/dismiss`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ ids: [n.id] }),
    }).catch(() => {});
  }

  // ── 命令面板命令集：动词开头的完整句 ──
  const cmds = $derived.by<Cmd[]>(() => {
    const out: Cmd[] = [];
    // 动作
    for (const a of accounts) {
      if (a.state === 'RUNNING' || a.state === 'PREPARING' || a.state === 'QUEUED') {
        out.push({ id: `stop:${a.id}`, label: `暂停 ${a.name}`, group: '动作', run: () => runStop(a.id, a.name) });
      } else {
        out.push({ id: `start:${a.id}`, label: `启动 ${a.name}`, group: '动作', run: () => runStart(a.id, a.name) });
      }
    }
    if (accounts.some((a) => a.state === 'RUNNING')) {
      out.push({ id: 'pause-all', label: '全部暂停', group: '动作', run: pauseAll });
    }
    out.push({ id: 'start-all', label: '启动所有空闲账号', group: '动作', run: startAll });
    out.push({ id: 'open-notif', label: '打开通知中心', group: '动作', run: openNotifications });
    out.push({ id: 'ai-settings', label: 'AI 托管设置', group: '动作', run: () => { paletteOpen = false; aiOpen = true; } });
    out.push({ id: 'help', label: '查看快捷键', group: '动作', run: () => { paletteOpen = false; notifOpen = false; shortcutsOpen = true; } });
    // 导航
    out.push({ id: 'nav-wall', label: '回到账号墙', group: '导航', run: () => go('#/wall') });
    for (const a of accounts) {
      out.push({ id: `nav:${a.id}:overview`, label: `打开 ${a.name}`, group: '导航', run: () => go(`#/a/${a.id}/overview`) });
      for (const [tab, label] of [['logs', '日志'], ['history', '历史'], ['config', '配置']] as const) {
        out.push({ id: `nav:${a.id}:${tab}`, label: `打开 ${a.name} 的${label}`, group: '导航', run: () => go(`#/a/${a.id}/${tab}`) });
      }
    }
    // 搜索
    if (acc) {
      out.push({ id: 'search-log', label: `在 ${acc.name} 的日志中搜索`, group: '搜索', run: () => {
        go(`#/a/${acc.id}/logs`);
        setTimeout(() => (document.querySelector('input[placeholder*="搜索"]') as HTMLInputElement | null)?.focus(), 120);
      } });
    }
    return out;
  });

  // ── 全局键盘 ──
  let gwPending = false;
  let gwTimer: any = null;

  function onKeydown(e: KeyboardEvent) {
    const typing = isTypingTarget(e.target);

    // Esc：永远是"退一层"
    if (e.key === 'Escape') {
      if (sheet) { closeSheet(); return; }
      if (paletteOpen) { paletteOpen = false; restoreFocusTo?.focus?.(); return; }
      if (shortcutsOpen) { shortcutsOpen = false; return; }
      if (notifOpen) { notifOpen = false; return; }
      if (debugOpen) { debugOpen = false; return; }
      if (aiOpen) { aiOpen = false; return; }
      return;
    }

    // ⌘⇧D / Ctrl+Shift+D：调试面板（开发者向，不进菜单）
    if ((e.metaKey || e.ctrlKey) && e.shiftKey && e.key.toLowerCase() === 'd') {
      e.preventDefault();
      debugOpen = !debugOpen;
      return;
    }

    // ⌘K / Ctrl+K：任何地方都可用（含输入框内）
    if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'k') {
      e.preventDefault();
      paletteOpen ? closePalette() : openPalette();
      return;
    }

    // 浮层打开时不处理单键
    if (paletteOpen || shortcutsOpen || notifOpen) return;
    if (typing) return;      // 单键不抢输入焦点

    if (e.key === '/') { e.preventDefault(); openPalette(); return; }
    if (e.key === '?') { e.preventDefault(); paletteOpen = false; notifOpen = false; shortcutsOpen = true; return; }

    // g w：依次按下回账号墙
    if (e.key === 'g') {
      gwPending = true;
      clearTimeout(gwTimer);
      gwTimer = setTimeout(() => { gwPending = false; }, 1200);
      return;
    }
    if (e.key === 'w' && gwPending) {
      gwPending = false;
      clearTimeout(gwTimer);
      go('#/wall');
      return;
    }

    // 1–9：切到第 N 个账号
    if (e.key >= '1' && e.key <= '9') {
      const a = accounts[Number(e.key) - 1];
      if (a) { e.preventDefault(); go(`#/a/${a.id}/overview`); return; }
    }

    // L / H / T / C：日志、历史、任务、配置抽屉
    if (acc) {
      const k = e.key.toLowerCase();
      if (k === 'l') { e.preventDefault(); openSheet('logs'); return; }
      if (k === 'h') { e.preventDefault(); openSheet('history'); return; }
      if (k === 't') { e.preventDefault(); openSheet('tasks'); return; }
      if (k === 'c') { e.preventDefault(); openSheet('config'); return; }
    }

    // s 启停当前账号
    if (e.key === 's' && acc) { e.preventDefault(); toggleAccount(); return; }
  }

  onMount(() => {
    window.addEventListener('keydown', onKeydown);
    return () => window.removeEventListener('keydown', onKeydown);
  });

  /** 状态点的颜色：和 StatusIcon 同一套语义（待命=灰，运行=绿，需处理=红） */
  function dotForState(st: DisplayState): string {
    if (st === 'RUNNING') return 'bg-[var(--green)]';
    if (st === 'NEEDS_HUMAN') return 'bg-[var(--red)]';
    if (st === 'QUEUED' || st === 'PREPARING') return 'bg-[var(--amber)]';
    return 'bg-[var(--dim2)]';
  }

  /** 顶部/墙卡的任务标题：待命/空闲时不显示「—」 */
  function currentTitle(a: Account): string {
    const d = displayState(a);
    if (d === 'STANDBY') return '待命';
    if (!a.current?.task || a.current.task === '—') return '空闲';
    return a.current.task_label ?? a.current.task;
  }

  /** 任务描述：重启后 step 会停在「等待事件」，按展示状态补成语义文案 */
  function currentStep(a: Account): string {
    const d = displayState(a);
    if (d === 'STANDBY') return '等待下一次调度';
    if (!a.current?.task || a.current.task === '—') return '等待启动';
    return a.current.step;
  }

  /** 聚合标记的代表色：一个桶里有失败就红，其次进行中 / 完成 / 计划 */
  // action.result 到达后清 pending 并提示真实结论
  $effect(() => {
    const list = stream.actionResults;
    if (!list.length) return;
    const latest = list[0];
    const w = actionWatch[latest.acc];
    if (!w) return;
    const { [latest.acc]: _, ...rest } = actionWatch;
    actionWatch = rest;
    setPending(latest.acc, null);
    showToast(
      latest.ok
        ? `${w.label}成功：${latest.reason}`
        : `${w.label}失败：${latest.reason}`,
    );
  });

  const liveLines = $derived(stream.logLines.filter(l => l.acc === (r.name === 'account' ? r.id : '')));
  /** 日志抽屉的唯一过滤入口：级别 + 搜索（文本或任务名） */
  const logFiltered = $derived(liveLines.filter(l =>
    (logLv === 'ALL' || l.lv.toUpperCase() === logLv)
    && (!logQ || l.text.includes(logQ) || (l.task || '').includes(logQ) || (l.task_label || '').includes(logQ))));

  const SHEET_TABS = ['logs', 'history', 'config', 'tasks', 'errors'] as const;
  type SheetTab = typeof SHEET_TABS[number] | 'detail' | 'service' | 'runner';
  const SHEET_TITLE: Record<string, string> = { logs: '日志', history: '历史', config: '配置', tasks: '任务', errors: '故障记录', detail: '任务详情', service: 'OAS 服务', runner: 'Runner 控制台' };
  let sheet = $state<SheetTab | null>(null);
  let connInfoOpen = $state(false);
  let statusInfo = $state<any>(null);
  let detailData = $state<RunDetail | null>(null);
  let detailLoading = $state(false);
  /** 从时间轴/日志跳到历史时只看某个任务；普通打开历史则为 null */
  let historyTask = $state<string | null>(null);
  let configFocus = $state<{ task: string; n: number } | null>(null);

  function openStatusInfo(a: Account) {
    const ds = displayState(a);
    statusInfo = {
      name: a.name,
      state: ds === 'STANDBY' ? '待命' : STATE_TEXT[a.state],
      raw: a.state,
      task: a.current?.task && a.current.task !== '—' ? (a.current.task_label || a.current.task) : '—',
      step: a.current?.step || '—',
      progress: Math.round((a.current?.progress || 0) * 100),
      next: a.next && a.next.task !== '—' ? `${a.next.label || a.next.task} · ${a.next.at}` : '无',
      issue: a.issue || null,
      health: a.health || [],
    };
  }

  function openSheet(t: SheetTab) {
    if (!acc) return;
    if (t === 'history') historyTask = null;
    go('#/a/' + acc.id + '/' + t);
  }

  function openHistory(task: string) {
    if (!acc) return;
    historyTask = task;
    go('#/a/' + acc.id + '/history');
  }

  function closeSheet() {
    sheet = null;
    detailData = null;
    if (acc) go('#/a/' + acc.id + '/overview');
  }

  let runnerInitial = $state('');
  function openRunner(arg?: any) {
    if (typeof arg === 'string') runnerInitial = arg;
    else runnerInitial = acc?.id ?? '';
    sheet = 'runner';
  }

  /** 打开单次任务详情（时间轴行/历史行），不默认跳日志 */
  async function openRunDetail(rid: string) {
    const a = acc;
    if (!a || !rid) return;
    sheet = 'detail';
    detailLoading = true;
    detailData = null;
    try {
      const res = await fetch(`/api/accounts/${encodeURIComponent(a.id)}/runs/${encodeURIComponent(rid)}`);
      if (res.ok) detailData = await res.json();
      else showToast('这条运行记录已不存在');
    } catch {
      showToast('读取运行详情失败');
    } finally {
      detailLoading = false;
    }
  }

  /** 让 AI 从未知界面截图里学一个关闭按钮模板（方案 B，不点击） */
  async function learnUi(id: string) {
    learningUi = id;
    try {
      const r = await fetch(`${API_BASE}/api/accounts/${encodeURIComponent(id)}/ui/learn`, {
        method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}',
      });
      const d = await r.json().catch(() => ({}));
      if (d.ok) showToast(`已学习模板「${d.label || d.template}」，下次遇到会自动尝试关闭`);
      else showToast(`学习失败：${d.error || ('HTTP ' + r.status)}`);
    } catch (e: any) {
      showToast(`学习失败：${e?.message ?? e}`);
    } finally {
      learningUi = null;
    }
  }

  function openService() {
    sheet = 'service';
  }

  function openLogsFor(task: string) {
    logQ = task;
    logLv = 'ALL';
    logView = 'time';
    openSheet('logs');
  }

  // 深链兼容：/logs /history /config 自动打开抽屉；/overview /timeline 落在主页面
  $effect(() => {
    const t = r.name === 'account' ? (r.tab || 'overview') : '';
    if (t && (SHEET_TABS as readonly string[]).includes(t)) sheet = t as SheetTab;
    else sheet = null;
  });

  /** 当日运行记录（时间轴用）：空档折叠后条高=真实时长 */
  let dayRuns = $state<any[]>([]);
  /** 7 天均值（计划条估算时长）—— 每个账号缓存 5 分钟 */
  let weekStats = $state<any[]>([]);
  let statCache: Record<string, { at: number; tasks: any[] }> = {};

  $effect(() => {
    const id = r.name === 'account' ? r.id : '';
    if (!id) return;
    let alive = true;
    const pullRuns = () => {
      fetch(`${API_BASE}/api/accounts/${id}/runs?days=1&limit=300`)
        .then((x) => (x.ok ? x.json() : []))
        .then((list) => { if (alive) dayRuns = Array.isArray(list) ? list : []; })
        .catch(() => { if (alive) dayRuns = []; });
    };
    pullRuns();
    // 任务结束后时间轴要自己长出来，不能等用户切页
    const timer = setInterval(pullRuns, 30_000);

    const cached = statCache[id];
    if (cached && Date.now() - cached.at < 300_000) {
      weekStats = cached.tasks;
    } else {
      fetch(`${API_BASE}/api/accounts/${id}/stats?days=7`)
        .then((x) => (x.ok ? x.json() : null))
        .then((d) => {
          if (!alive || !d) return;
          weekStats = Array.isArray(d.tasks) ? d.tasks : [];
          statCache[id] = { at: Date.now(), tasks: weekStats };
        })
        .catch(() => { if (alive) weekStats = []; });
    }
    return () => { alive = false; clearInterval(timer); };
  });

  onMount(() => {
    stream.start();
    void refreshAiStatus();
    return () => stream.stop();
  });

  function go(h: string) { routeState = parseHash(h); try { window.location.hash = h; } catch {} }

  // counts
  const stream = createStream();
  const accounts = $derived(stream.accounts);
  let toast = $state<string | null>(null);
  let toastTimer: any = null;
  function showToast(msg: string) {
    toast = msg;
    if (toastTimer) clearTimeout(toastTimer);
    toastTimer = setTimeout(() => { toast = null; }, 2200);
  }
  const running = $derived(accounts.filter(a => a.state === 'RUNNING').length);
  const queued = $derived(accounts.filter(a => a.state === 'QUEUED' || a.state === 'PREPARING').length);
  const need = $derived(accounts.filter(a => a.state === 'NEEDS_HUMAN').length);

  const WALL_GROUPS = [
    { key: 'need', label: '需处理', states: ['NEEDS_HUMAN'] },
    { key: 'run', label: '运行中', states: ['RUNNING', 'PREPARING', 'QUEUED'] },
    { key: 'standby', label: '待命', states: ['STANDBY'] },
    { key: 'wait', label: '等待', states: ['WAITING', 'COOLDOWN'] },
    { key: 'idle', label: '忽略', states: ['IDLE'] },
  ] as const;
  const wallGroups = $derived(
    WALL_GROUPS
      .map((g) => ({ ...g, items: accounts.filter((a) => (g.states as readonly string[]).includes(displayState(a))) }))
      .filter((g) => g.items.length > 0),
  );
  /** 空闲组默认折叠：首屏先给「要处理的」和「在跑的」 */
  let collapsed = $state<Set<string>>(new Set(['idle']));
  function toggleGroup(key: string) {
    const next = new Set(collapsed);
    if (next.has(key)) { next.delete(key); } else { next.add(key); }
    collapsed = next;
  }

  // log state
  let logQ = $state('');
  let logLv = $state('ALL');
  let logFollow = $state(true);
  /** 日志视图：按时间流水 / 按任务分组（UI-SPEC §4.4） */
  let logView = $state<'time' | 'task'>('time');
  /** 分组视图里展开了哪些任务 */
  let openGroups = $state<Set<string>>(new Set());

</script>

<div class="h-full flex flex-col app-shell">
  {#if stream.conn === 'offline'}
    <div class="px-4 py-1.5 text-[12.5px] bg-[#2a2210] border-b border-[#4a3a1c] text-[var(--amber)] flex items-center gap-2">
      与引擎断开 · 每 {2}s 重试 · 当前显示本地快照
      <button class="ml-2 px-2 py-0.5 rounded border border-[#4a3a1c]" onclick={() => stream.connect()}>立即重试</button>
    </div>
  {:else if stream.conn === 'online' && stream.syncedCount > 0}
    <div class="px-4 py-1.5 text-[12.5px] bg-[#0f2a1c] border-b border-[#1f5a3a] text-[var(--green)]">已连接引擎 · 已同步 {stream.syncedCount} 条遗漏事件</div>
  {/if}
  {#if paletteOpen}
    <CommandPalette commands={cmds} onclose={closePalette} />
  {/if}
  {#if notifOpen}
    <NotifDrawer
      items={notifications}
      ontrace={(n) => { notifOpen = false; go(`#/a/${n.acc}/errors`); }}
      onclose={() => (notifOpen = false)}
      onact={notifAct}
      onreadall={() => (notifications = markAllRead(notifications))}
      onopen={openNotifFor}
    />
  {/if}
  {#if shortcutsOpen}
    <ShortcutSheet onclose={() => (shortcutsOpen = false)} />
  {/if}
  {#if shotView}
    <ScreenshotViewer aid={shotView.aid} span={shotView.span} onclose={() => (shotView = null)} />
  {/if}
  {#if debugOpen}
    <DebugPanel events={stream.rawEvents} onclose={() => (debugOpen = false)} />
  {/if}
  {#if aiOpen}
    <AiPanel onclose={() => { aiOpen = false; void refreshAiStatus(); }} onchange={refreshAiStatus} />
  {/if}
  {#if sheet && (acc || sheet === 'service' || sheet === 'runner')}
    <div class="fixed inset-0 z-[54] bg-black/40" role="presentation" onclick={closeSheet}></div>
    <div
      class="fixed top-0 right-0 bottom-0 z-[55] w-[min(760px,100vw)] bg-[var(--panel)] border-l border-[var(--line2)] shadow-2xl flex flex-col"
      role="dialog"
      aria-label={SHEET_TITLE[sheet]}
    >
      <header class="flex items-center gap-2 px-4 h-[52px] border-b border-[var(--line)] shrink-0">
        <span class="text-[13.5px] font-semibold">{SHEET_TITLE[sheet]}</span>
        <span class="text-[11.5px] text-[var(--dim2)]">{acc?.name ?? ''}</span>
        <div class="flex-1"></div>
        <button class="text-[var(--dim)] hover:text-[var(--text)] px-1" onclick={closeSheet} aria-label="关闭"><X size={15} /></button>
      </header>
      <div class="flex-1 min-h-0 overflow-y-auto overscroll-contain p-4">
        {#if sheet === 'errors' && acc}
          <ErrorTrace aid={acc.id} onscreenshot={(span) => openScreenshot(acc.id, span)} />
        {:else if sheet === 'tasks' && acc}
          <TaskManager aid={acc.id} onadvanced={(task) => { configFocus = { task, n: (configFocus?.n ?? 0) + 1 }; openSheet('config'); }} />
        {:else if sheet === 'service'}
          <ServicePanel onmessage={showToast} />
        {:else if sheet === 'runner'}
          <RunnerPanel onmessage={showToast} initialAccount={runnerInitial} />
        {:else if sheet === 'logs'}
            <div class="flex items-center gap-2 mb-3 flex-wrap">
              <!-- 视图切换：segmented control（规格要求，不用下拉） -->
              <div class="flex rounded-lg border border-[var(--line)] overflow-hidden shrink-0">
                {#each [['time','按时间'],['task','按任务']] as [v, label]}
                  <button class="text-[12px] px-2.5 py-1.5 {logView === v
                    ? 'bg-[var(--panel2)] text-[var(--text)]'
                    : 'text-[var(--dim2)] hover:text-[var(--dim)]'}"
                    onclick={() => (logView = v)}
                    aria-pressed={logView === v}
                  >{label}</button>
                {/each}
              </div>
              <input class="flex-1 min-w-[140px] text-[12.5px] px-3 py-1.5 rounded-lg bg-[var(--panel2)] border border-[var(--line)] outline-none focus:border-[var(--blue)]" placeholder="搜索日志…" bind:value={logQ} />
              {#if logQ.trim()}
                <button class="text-[11.5px] px-2 py-1.5 rounded-lg border border-[var(--line)] text-[var(--violet)] shrink-0"
                  onclick={() => openHistory(logQ.trim())}>看该任务历史</button>
              {/if}
              <select class="text-[12.5px] px-2 py-1.5 rounded-lg bg-[var(--panel2)] border border-[var(--line)]" bind:value={logLv}>
                {#each ['ALL','INFO','WARN','ERROR','DEBUG'] as lv}<option>{lv}</option>{/each}
              </select>
              <button class="text-[12px] px-2.5 py-1.5 rounded-lg border border-[var(--line)] {logFollow?'bg-[var(--panel2)]':'text-[var(--dim2)]'}" onclick={() => logFollow = !logFollow}>跟随</button>
            </div>
            {#if logView === 'task'}
              <!-- 按任务分组：先看"哪个任务有问题"，再展开细节 -->
              {@const groups = sortGroups(groupByTask(logFiltered))}
              <div class="space-y-1 ">
                {#if groups.length === 0}
                  <div class="text-[12px] text-[var(--dim2)] py-4 text-center">没有匹配的日志</div>
                {/if}
                {#each groups as g}
                  {@const open = openGroups.has(g.task)}
                  <div class="rounded-lg border border-[var(--line)] overflow-hidden">
                    <button class="w-full flex items-center gap-2 px-2.5 py-1.5 text-left hover:bg-[var(--panel2)]"
                      onclick={() => {
                        const next = new Set(openGroups);
                        if (open) next.delete(g.task); else next.add(g.task);
                        openGroups = next;
                      }}
                      aria-expanded={open}>
                      <span class="text-[var(--dim2)] w-3 shrink-0"><ChevronDown size={12} class={open ? '' : '-rotate-90'} /></span>
                      <span class="text-[12px] flex-1 min-w-0 truncate">{g.label ?? g.task}</span>
                      {#if g.errors}
                        <span class="text-[10.5px] px-1.5 py-0.5 rounded bg-[var(--red)]/20 text-[var(--red)] shrink-0">{g.errors} 错</span>
                      {/if}
                      {#if g.warns}
                        <span class="text-[10.5px] px-1.5 py-0.5 rounded bg-[var(--amber)]/20 text-[var(--amber)] shrink-0">{g.warns} 警</span>
                      {/if}
                      <span class="text-[11px] font-mono text-[var(--dim2)] shrink-0">×{g.count}</span>
                      <span class="text-[10.5px] font-mono text-[var(--dim2)] shrink-0 hidden sm:inline">{g.first}–{g.last}</span>
                    </button>
                    {#if open}
                      <div class="border-t border-[var(--line)] px-2 py-1 space-y-0.5 bg-[var(--bg)]/40">
                        {#each g.lines as l}
                          <div class="flex flex-wrap gap-x-2 py-0.5">
                            <span class="text-[11px] font-mono text-[var(--dim2)] w-14 shrink-0">{l.t}</span>
                            <span class="w-10 shrink-0 text-[10.5px] {l.lv==='error'||l.lv==='critical'?'text-[var(--red)]':l.lv==='warn'||l.lv==='warning'?'text-[var(--amber)]':l.lv==='debug'?'text-[var(--dim2)]':'text-[var(--green)]'}">{l.lv}</span>
                            <span class="flex-1 min-w-0 text-[11.5px] font-mono break-words">{l.text}{#if l.rep && l.rep>1}<span class="text-[var(--dim2)]"> ×{l.rep}</span>{/if}</span>
                          </div>
                        {/each}
                      </div>
                    {/if}
                  </div>
                {/each}
              </div>
            {:else}
            <div class="font-mono text-[12px] space-y-0.5 ">
              {#if liveLines.length === 0}
                <div class="text-[12px] text-[var(--dim2)] py-4 text-center">
                  还没有日志。引擎运行时这里会实时显示。
                </div>
              {/if}
              {#if logFiltered.length === 0}
                <div class="text-[12px] text-[var(--dim2)] py-4 text-center">没有匹配的日志</div>
              {/if}
              {#each logFiltered as l}
                <!-- 小屏隐藏任务列（改为行内第二行），见 UI-SPEC §7 -->
                <div class="flex flex-wrap gap-x-2 gap-y-0 py-0.5 px-1 rounded hover:bg-[var(--panel2)]">
                  <span class="text-[var(--dim2)] w-16 shrink-0">{l.t}</span>
                  <span class="w-12 shrink-0 {l.lv==='error'?'text-[var(--red)]':l.lv==='warn'?'text-[var(--amber)]':l.lv==='debug'?'text-[var(--dim2)]':'text-[var(--green)]'}">{l.lv}</span>
                  <span class="hidden sm:inline text-[var(--blue)] w-28 shrink-0 truncate">{l.task_label ?? l.task}</span>
                  <span class="flex-1 min-w-0 break-words">
                    <span class="sm:hidden text-[var(--blue)] mr-1.5">[{l.task_label ?? l.task}]</span>{l.text}{#if l.rep && l.rep>1}<span class="text-[var(--dim2)]"> ×{l.rep}</span>{/if}
                  </span>
                </div>
              {/each}
            </div>
            {/if}
        {:else if sheet === 'detail'}
          <TaskDetail data={detailData} loading={detailLoading}
            onopenlog={(task: string) => openLogsFor(task)}
            onopenhistory={(task: string) => openHistory(task)} />
        {:else if sheet === 'history'}
          <HistoryPanel aid={acc.id} task={historyTask ?? undefined} onpublish={showToast} />
        {:else}
          {#if acc?.handling?.active}
            <div class="mb-3"><HandlingBar handling={acc.handling} /></div>
          {/if}
          <ConfigPanel aid={acc.id} accName={acc.name} onpublish={showToast}
            canWrite={stream.canWriteConfig} canHotload={stream.canHotload}
            focusTask={configFocus?.task ?? ''} focusNonce={configFocus?.n ?? 0}
            writeReason={stream.envChecks?.config_write?.reason ?? ''} />
        {/if}
      </div>
    </div>
  {/if}
  {#if statusInfo}
    <div class="fixed inset-0 z-[70] bg-black/45 flex items-center justify-center p-4" role="presentation" tabindex="-1"
      onclick={() => (statusInfo = null)}
      onkeydown={(e) => { if (e.key === 'Escape') statusInfo = null; }}>
      <div class="w-full max-w-[460px] rounded-[var(--r)] border border-[var(--line2)] bg-[var(--panel)] shadow-2xl"
        role="dialog" aria-modal="true" aria-label="账号状态详情" tabindex="-1"
        onclick={(e) => e.stopPropagation()}
        onkeydown={(e) => e.stopPropagation()}>
        <div class="flex items-center gap-2 px-4 py-3 border-b border-[var(--line)]">
          <span class="text-[14px] font-semibold">{statusInfo.name}</span>
          <span class={statusInfo.raw === 'NEEDS_HUMAN' ? 'text-[var(--red)]' : statusInfo.raw === 'RUNNING' ? 'text-[var(--green)]' : 'text-[var(--dim)]'}>{statusInfo.state}</span>
          <span class="text-[10.5px] text-[var(--dim2)] font-mono">{statusInfo.raw}</span>
          <button class="ml-auto text-[var(--dim2)] hover:text-[var(--text)]" onclick={() => (statusInfo = null)} aria-label="关闭"><X size={15} /></button>
        </div>
        <div class="p-4 space-y-2 text-[11.5px]">
          <div class="grid grid-cols-[72px_1fr] gap-y-1 gap-x-2">
            <span class="text-[var(--dim2)]">当前任务</span><span class="text-[var(--text)]">{statusInfo.task}</span>
            <span class="text-[var(--dim2)]">当前步骤</span><span class="text-[var(--dim)]">{statusInfo.step}</span>
            <span class="text-[var(--dim2)]">进度</span><span class="font-mono">{statusInfo.progress}%</span>
            <span class="text-[var(--dim2)]">下一步</span><span class="text-[var(--dim)]">{statusInfo.next}</span>
          </div>
          {#if statusInfo.health.length}
            <div>
              <div class="text-[10px] text-[var(--dim2)] mb-1">健康检查</div>
              {#each statusInfo.health as h}
                <div class="flex gap-2 font-mono text-[10.5px]">
                  <span class={healthColor(h[2])}>{h[1]}</span>
                  <span class="text-[var(--dim2)]">{h[0]}</span>
                  <span class={healthColor(h[2]) + ' opacity-70'}>{h[2]}</span>
                </div>
              {/each}
            </div>
          {/if}
          {#if !statusInfo.issue && !statusInfo.health.length}
            <div class="text-[var(--dim2)]">没有额外的错误/健康信息；状态正常。</div>
          {/if}
        </div>
      </div>
    </div>
  {/if}

  {#if toast}
    <!-- toast 抬高到批次条之上（sticky 条约 44px 高），避免遮挡配置页底栏 -->
    <div class="fixed bottom-[60px] left-1/2 -translate-x-1/2 z-50 max-w-[90vw] px-4 py-2 rounded-lg bg-[var(--panel2)] border border-[var(--line2)] text-[13px] shadow-lg">{toast}</div>
  {/if}
  <!-- top bar -->
  <header class="flex items-center gap-3 px-4 h-[52px] min-w-0 overflow-hidden border-b border-[var(--line)] bg-[rgba(14,17,22,.85)] backdrop-blur">
    <button class="flex items-center gap-2 font-bold tracking-wide shrink-0 whitespace-nowrap" onclick={() => go('#/wall')}>
      <span class="w-[9px] h-[9px] rounded-full bg-[var(--green)] shadow-[0_0_0_4px_rgba(61,220,132,.12)]"></span>
      OAS Cockpit <small class="text-[var(--dim2)] font-medium text-[11px]">v2</small>
    </button>
    <div class="flex-1 min-w-4"></div>
    <button class="ghost top-btn shrink-0" onclick={openService}
      title="OAS 管理（启停/更新/仓库分支/版本）" aria-label="OAS 管理">
      <span class="hidden sm:inline">OAS</span><span class="sm:hidden">⚙</span>
    </button>
    <button class="ghost top-btn shrink-0" onclick={openRunner}
      title="Runner 控制台（Phase 1 只观察）" aria-label="Runner 控制台">
      <span class="hidden sm:inline">Runner</span><span class="sm:hidden">R</span>
    </button>

    <button
      class="top-btn flex items-center gap-1.5 text-[11.5px] px-2 py-1 rounded-md border whitespace-nowrap shrink-0 {aiStatus?.enabled ? 'border-[var(--violet)]/50 text-[var(--violet)] bg-[var(--violet)]/10' : 'border-[var(--line)] text-[var(--dim2)]'}"
      title="AI 托管设置"
      aria-label={aiStatus?.enabled ? 'AI 托管设置（已启用）' : 'AI 托管设置（未启用）'}
      onclick={() => (aiOpen = true)}
    >
      <span class="w-1.5 h-1.5 rounded-full {aiStatus?.enabled ? 'bg-[var(--violet)]' : 'bg-[var(--dim2)]'}"></span>
      <span class="hidden sm:inline">AI {aiStatus?.enabled ? (aiStatus.mode === 'auto' ? '自动执行' : '仅建议') : '未启用'}</span>
    </button>
    <button
      class="top-btn text-[11.5px] px-2 py-0.5 rounded-md border whitespace-nowrap shrink-0 {stream.conn==='online'?'border-[#1f5a3a] text-[var(--green)]':stream.conn==='connecting'?'border-[var(--line2)] text-[var(--dim2)]':'border-[#4a3a1c] text-[var(--amber)]'}"
      title="连接详情（点击查看原因）"
      aria-label="连接状态详情"
      onclick={() => (connInfoOpen = !connInfoOpen)}
    >
      <span class="hidden sm:inline">{stream.conn==='online'?'事件流已连接':stream.conn==='connecting'?'连接引擎中…':'连接异常'}</span>
      <span class="sm:hidden" aria-hidden="true">{stream.conn==='online'?'●':stream.conn==='connecting'?'◐':'▲'}</span>
    </button>
  </header>

  {#if connInfoOpen}
    <div class="fixed top-[58px] right-3 z-[60] w-[320px] rounded-[var(--r)] border border-[var(--line2)] bg-[var(--panel)] shadow-2xl p-3 text-[11.5px]">
      <div class="flex items-center gap-2 mb-2">
        <span class="font-medium text-[12px]">事件流连接</span>
        <span class="px-1.5 py-0.5 rounded {stream.conn==='online'?'text-[var(--green)] bg-[var(--green)]/10':stream.conn==='connecting'?'text-[var(--dim)] bg-[var(--panel2)]':'text-[var(--amber)] bg-[var(--amber)]/10'}">{stream.conn}</span>
        <button class="ml-auto text-[var(--dim2)] hover:text-[var(--text)]" onclick={() => (connInfoOpen = false)} aria-label="关闭"><X size={14} /></button>
      </div>
      <div class="space-y-1 font-mono text-[10.5px] text-[var(--dim)]">
        <div>API: {stream.apiBase || '同源'}</div>
        <div>重连尝试: {stream.attempts}{stream.nextRetryMs ? ` · 下次 ${Math.round(stream.nextRetryMs/1000)}s 后` : ''}</div>
        <div>已同步遗漏事件: {stream.syncedCount}</div>
        <div>服务端时间: {stream.serverTime || '—'}</div>
        {#if stream.lastError}<div class="text-[var(--amber)] whitespace-pre-wrap break-all">错误: {stream.lastError}</div>{/if}
      </div>
      <div class="flex gap-2 mt-2">
        <button class="px-2 py-1 rounded border border-[var(--line)]" onclick={() => { stream.connect(); connInfoOpen = false; }}>立即重连</button>
        <button class="px-2 py-1 rounded border border-[var(--line)]" onclick={() => { stream.connect(); }}>重连并保持</button>
      </div>
    </div>
  {/if}

  <div class="flex flex-1 min-h-0 min-w-0 {r.name === 'account' ? 'pt-[42px] md:pt-0' : ''}">
    <!-- rail -->
    {#if r.name === 'account'}
    <!-- ≥820px：左侧竖栏 -->
    <aside class="hidden md:flex w-[220px] shrink-0 border-r border-[var(--line)] flex-col bg-[var(--panel)]/40">
      <div class="flex items-center justify-between px-3 py-2 text-[12px] text-[var(--dim2)] border-b border-[var(--line)]">
        <span>账号</span>
        <button class="text-[11px] px-2 py-0.5 rounded border border-[var(--line)]" onclick={() => go('#/wall')}>全部</button>
      </div>
      <div class="flex-1 overflow-y-auto p-2 space-y-1">
        {#each accounts.filter((a) => displayState(a) !== 'IDLE') as a}
          <button class="w-full text-left px-2 py-1.5 rounded-lg hover:bg-[var(--panel2)] {a.id === r.id ? 'bg-[var(--panel2)]' : ''}" onclick={() => go('#/a/'+a.id+'/overview')}>
            <div class="flex items-center gap-2 text-[13px]">
              <span class="w-2 h-2 rounded-full cursor-pointer {dotForState(displayState(a))}" role="button" tabindex="0" title="点击查看状态详情"
                onclick={(e) => { e.stopPropagation(); openStatusInfo(a); }}
                onkeydown={(e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); e.stopPropagation(); openStatusInfo(a); } }}></span>
              <span class="font-medium">{a.name}</span>
            </div>
            <span class="inline-block text-[11px] text-[var(--dim2)] ml-4 truncate text-left cursor-pointer" title="点击查看状态详情"
                role="button" tabindex="0"
                onclick={(e) => { e.stopPropagation(); openStatusInfo(a); }}
                onkeydown={(e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); e.stopPropagation(); openStatusInfo(a); } }}>
                <StatusIcon state={displayState(a)} size={10} />
              </span>
          </button>
        {/each}
      </div>
    </aside>

    <!-- <820px：顶部横向账号 chips -->
    <div class="md:hidden fixed top-[52px] left-0 right-0 z-30 bg-[var(--panel)] border-b border-[var(--line)]">
      <div class="flex items-center gap-2 px-3 py-2 overflow-x-auto no-scrollbar">
        <button class="shrink-0 text-[11.5px] px-2 py-1 rounded-md border border-[var(--line)]"
          onclick={() => go('#/wall')}>← 全部</button>
        {#each accounts.filter((a) => displayState(a) !== 'IDLE') as a}
          <button class="shrink-0 flex items-center gap-1.5 text-[12.5px] px-2.5 py-1 rounded-md border
            {a.id === r.id ? 'border-[var(--blue)] bg-[var(--panel2)]' : 'border-[var(--line)]'}"
            onclick={() => go('#/a/'+a.id+'/overview')}>
            <span class="w-1.5 h-1.5 rounded-full {dotForState(displayState(a))}"></span>{a.name}
          </button>
        {/each}
      </div>
    </div>
    {/if}

    <main class="flex-1 overflow-y-auto p-3.5 sm:p-5 min-w-0 overflow-x-hidden {sheet ? 'overflow-hidden' : ''}">
      {#if r.name === 'wall'}
        <div class="mb-4 flex items-center justify-between">
          <h1 class="text-[19px] font-semibold">全部账号 ({accounts.length})</h1>
          <div class="flex gap-1.5">
            <button class="inline-flex items-center gap-1 px-2.5 py-1.5 rounded-lg bg-[var(--green)] text-[#0b2a1a] text-[12px] font-medium"
              title="新增账号" onclick={() => go('#/wizard')}>
              <Plus size={14} /> 新增账号
            </button>
            {#if stream.canControl}
              <button class="p-1.5 rounded-lg border border-[var(--line)] bg-[var(--panel)] text-[var(--dim)] hover:text-[var(--text)] disabled:opacity-40"
                title="全部开始" aria-label="全部开始" disabled={!stream.writable} onclick={startAll}>
                {#if Object.values(pending).some((p) => p.includes('启动'))}
                  <span class="text-[11px] px-0.5">…</span>
                {:else}
                  <Play size={14} fill="currentColor" />
                {/if}
              </button>
              <button class="p-1.5 rounded-lg border border-[var(--line)] bg-[var(--panel)] text-[var(--dim)] hover:text-[var(--text)] disabled:opacity-40"
                title="全部暂停" aria-label="全部暂停" disabled={!stream.writable} onclick={pauseAll}>
                {#if Object.values(pending).some((p) => p.includes('停止'))}
                  <span class="text-[11px] px-0.5">…</span>
                {:else}
                  <Pause size={14} />
                {/if}
              </button>
            {/if}
          </div>
        </div>
        {#if accounts.length === 0}
          <div class="rounded-[var(--r)] border border-dashed border-[var(--line2)] bg-[var(--panel)]/40 p-10 text-center">
            {#if !stream.loaded}
              <div class="text-[14px] text-[var(--dim)]">还没有连上引擎</div>
              <div class="text-[12px] text-[var(--dim2)] mt-1">
                启动 gateway 后会自动连接；也可点右上角「立即重试」。
              </div>
              <div class="text-[11px] text-[var(--dim2)] mt-2 font-mono">
                gateway/.venv/bin/python gateway/main.py
              </div>
            {:else if accounts.length === 0}
              <div class="text-[14px] text-[var(--dim)]">还没有账号</div>
              <div class="text-[12px] text-[var(--dim2)] mt-1">
                引擎连上了，但还没有任何账号配置。
              </div>
              {#if stream.canCreateAccount}
                <button class="mt-3 text-[12.5px] px-3 py-1.5 rounded-lg bg-[var(--green)] text-[#0b2a1a] font-medium"
                  onclick={() => go('#/wizard')}>用向导创建</button>
              {/if}
            {/if}
          </div>
        {/if}
        <div class="grid gap-[var(--grid-gap)] grid-cols-[repeat(auto-fill,minmax(min(100%,260px),1fr))]">
          {#each wallGroups as g}
            <div class="col-span-full flex items-center gap-2 mt-2 first:mt-0">
              <button class="flex items-center gap-1.5 text-[12px] text-[var(--dim)] hover:text-[var(--text)]"
                onclick={() => toggleGroup(g.key)} aria-expanded={!collapsed.has(g.key)}>
                <ChevronRight size={12} class="{collapsed.has(g.key) ? '' : 'rotate-90'} transition-transform" />
                <span class="font-medium">{g.label}</span>
                <span class="font-mono text-[11px] text-[var(--dim2)]">{g.items.length}</span>
              </button>
            </div>
            {#if !collapsed.has(g.key)}
              {#each g.items as a}
            <div class="rounded-[var(--r)] border border-[var(--line)] bg-[var(--panel)] p-[var(--card-pad)] flex flex-col gap-[var(--card-gap)]">
              <div class="flex items-center justify-between gap-2 min-w-0">
                <div class="flex items-center gap-2 min-w-0">
                  <span class="w-2 h-2 rounded-full shrink-0 cursor-pointer {dotForState(displayState(a))}" role="button" tabindex="0" title="点击查看状态详情"
                    onclick={(e) => { e.stopPropagation(); openStatusInfo(a); }}
                    onkeydown={(e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); e.stopPropagation(); openStatusInfo(a); } }}></span>
                  <span class="font-semibold text-[15px] truncate">{a.name}</span>
                  <button class="inline-flex items-center px-1.5 py-0.5 rounded bg-[var(--panel2)] shrink-0" title="点击查看状态详情"
                    onclick={(e) => { e.stopPropagation(); openStatusInfo(a); }}><StatusIcon state={displayState(a)} size={11} /></button>
                </div>
                <button class="text-[var(--dim2)] hover:text-[var(--text)] shrink-0 p-0.5" title={a.interaction_paused ? '恢复交互' : '暂停交互'}
                  aria-label={a.interaction_paused ? '恢复交互' : '暂停交互'}
                  onclick={(e) => { e.stopPropagation(); void toggleInteraction(a); }}>
                  {#if a.interaction_paused}<PlayCircle size={14} class="text-[var(--amber)]" />{:else}<PauseCircle size={14} />{/if}
                </button>
                <button class="text-[var(--dim2)] hover:text-[var(--text)] shrink-0 p-0.5" title={`打开 ${a.name}`} aria-label={`打开 ${a.name}`}
                  onclick={() => go('#/a/'+a.id+'/overview')}>
                  <ArrowRight size={14} />
                </button>
              </div>
              {#if a.handling?.active}
                <HandlingBar handling={a.handling} compact />
              {/if}
              <div class="min-w-0">
                <div class="flex items-baseline gap-2 min-w-0">
                  <span class="text-[14px] font-medium truncate">{currentTitle(a)}</span>
                  <span class="text-[11px] text-[var(--dim2)] truncate">{currentStep(a)}</span>
                  <span class="ml-auto font-mono text-[10.5px] text-[var(--dim2)] shrink-0">{Math.round(a.current.progress*100)}%</span>
                </div>
                <div class="mt-1 h-1 rounded bg-[var(--panel2)] overflow-hidden" role="progressbar"
                  aria-valuenow={Math.round(a.current.progress*100)} aria-valuemin="0" aria-valuemax="100">
                  <div class="h-full bg-[var(--blue)]" style="width:{Math.round(a.current.progress*100)}%"></div>
                </div>
              </div>
              <div class="flex items-center justify-between gap-2 text-[11px] font-mono text-[var(--dim2)] min-w-0">
                <span class="truncate">{a.next && a.next.task !== '—' ? `下一步 ${a.next.label ?? a.next.task} · ${a.next.at}` : '下一步：无'}</span>
                <span class="shrink-0">今日 {a.stats.done}{accStatsRate(a) !== null ? ' · ' + accStatsRate(a) + '%' : ''}</span>
              </div>
              {#if a.issue}
                <div class="px-2.5 py-2 rounded-lg border border-[var(--red)]/40 bg-[rgba(248,113,113,.06)]">
                  <div class="flex items-center gap-2 min-w-0">
                    <span class="font-medium text-[12px] text-[var(--red)] truncate">{a.issue.title}</span>
                    <div class="flex-1"></div>
                    {#if stream.canControl}
                      <button class="text-[11px] px-2 py-0.5 rounded bg-[var(--green)] text-[#0b2a1a] font-medium shrink-0"
                        disabled={!stream.writable || !!isPending(a.id)}
                        onclick={() => reconnectAccount(a.id, a.name)}>{isPending(a.id) === '重连…' ? '重连中…' : '重连'}</button>
                    {/if}
                    {#if stream.canScreenshot}
                      <button class="text-[11px] px-2 py-0.5 rounded border border-[var(--line)] text-[var(--dim)] shrink-0"
                        onclick={() => openScreenshot(a.id)}>看截图</button>
                    {/if}
                  </div>
                </div>
              {/if}
            </div>
              {/each}
            {/if}
          {/each}
        </div>
      {:else if r.name === 'account' && acc}
        <div class="mb-3">
          <div class="flex items-center gap-3 mb-1 flex-wrap">
            <h1 class="text-[22px] font-semibold">{acc.name}</h1>
            <button
              class="relative inline-flex items-center justify-center h-7 w-7 rounded-md border border-[var(--line)] text-[var(--dim)] hover:text-[var(--text)]"
              title="消息通知"
              aria-label="打开消息通知"
              onclick={() => { notifOpen = true; notifications = markAllRead(notifications); void markServerRead(notifications.map((n) => n.id)); }}
            >
              <Bell size={14} />
              {#if unread}
                <span class="absolute -top-1 -right-1 min-w-[15px] h-[15px] px-1 rounded-full bg-[var(--red)] text-[#2a0b0b] text-[9.5px] leading-[15px] text-center font-mono">{unread}</span>
              {/if}
            </button>
            <button class="inline-flex" title="点击查看状态详情" aria-label="状态详情"
              onclick={() => openStatusInfo(acc)}><StatusIcon state={displayState(acc)} size={14} /></button>
            <div class="flex-1 min-w-4"></div>
            {#if stream.canControl}
              <button class="h-7 px-2.5 text-[11.5px] rounded-lg bg-[var(--panel2)] border border-[var(--line)] disabled:opacity-50"
                disabled={!stream.writable || !!isPending(acc.id)} onclick={toggleAccount}>
                {isPending(acc.id) ?? (acc.state === 'RUNNING' || acc.state === 'PREPARING' || acc.state === 'QUEUED' ? '暂停' : '开始')}
              </button>
            {/if}
            <div class="flex items-center gap-1 shrink-0">
              <button class="h-7 w-7 inline-flex items-center justify-center rounded-md border border-[var(--line)] {acc.interaction_paused ? 'text-[var(--amber)]' : 'text-[var(--dim)]'} hover:text-[var(--text)]" title={acc.interaction_paused ? '恢复交互' : '暂停交互'} aria-label={acc.interaction_paused ? '恢复交互' : '暂停交互'} onclick={() => toggleInteraction(acc)}>
                {#if acc.interaction_paused}<PlayCircle size={14} />{:else}<PauseCircle size={14} />{/if}
              </button>
              <button class="h-7 w-7 inline-flex items-center justify-center rounded-md border border-[var(--line)] text-[var(--dim)] hover:text-[var(--text)]" title="故障记录" aria-label="故障记录" onclick={() => openSheet('errors')}>
                <AlertTriangle size={14} />
              </button>
              <button class="h-7 w-7 inline-flex items-center justify-center rounded-md border border-[var(--line)] text-[var(--dim)] hover:text-[var(--text)]" title="任务（T）" aria-label="任务" onclick={() => openSheet('tasks')}>
                <ListChecks size={14} />
              </button>
              <button class="h-7 w-7 inline-flex items-center justify-center rounded-md border border-[var(--line)] text-[var(--dim)] hover:text-[var(--text)]" title="日志（L）" aria-label="日志" onclick={() => openSheet('logs')}>
                <ScrollText size={14} />
              </button>
              <button class="h-7 w-7 inline-flex items-center justify-center rounded-md border border-[var(--line)] text-[var(--dim)] hover:text-[var(--text)]" title="历史（H）" aria-label="历史" onclick={() => openSheet('history')}>
                <History size={14} />
              </button>
              <button class="h-7 w-7 inline-flex items-center justify-center rounded-md border border-[var(--line)] text-[var(--dim)] hover:text-[var(--text)]" title="配置（C）" aria-label="配置" onclick={() => openSheet('config')}>
                <SlidersHorizontal size={14} />
              </button>
              <button class="h-7 px-2 inline-flex items-center justify-center rounded-md border border-[var(--line)] text-[var(--dim)] hover:text-[var(--text)] text-[11px]" title="Runner 控制台" aria-label="Runner 控制台" onclick={() => openRunner(acc.id)}>
                Runner
              </button>
            </div>
          </div>
          <div class="flex flex-wrap items-center gap-x-3 gap-y-1 text-[11px] font-mono text-[var(--dim2)]">
            <span>{acc.emu && acc.emu !== '—' ? acc.emu : '未配置设备'}</span>
            {#if acc.interaction_paused}<span class="text-[var(--amber)]">已暂停 OASGate 交互</span>{/if}
            {#each (acc.health ?? []).slice(0, 2) as h, i}
                <span class="inline-flex items-center {h[2] === 'ok' ? 'text-[var(--green)]' : h[2] === 'warn' ? 'text-[var(--amber)]' : h[2] === 'fail' ? 'text-[var(--red)]' : 'text-[var(--dim2)]'}"
                  title={`${h[0]}：${h[1]}${h[2] === 'dim' ? '（暂无数据）' : ''}`} aria-label={`${h[0]}：${h[1]}`}>
                  {#if i === 0}
                    <Link2 size={13} />
                  {:else}
                    <Monitor size={13} />
                  {/if}
                </span>
            {/each}
            <span>今日总任务 <b class="text-[var(--text)]">{acc.stats.total ?? acc.stats.done}</b>（成功 <b class="text-[var(--green)]">{acc.stats.ok}</b>）</span>
            {#if accStatsRate(acc) !== null}<span>成功率 <b class="text-[var(--text)]">{accStatsRate(acc)}%</b></span>{/if}
            <span>总耗时 <b class="text-[var(--text)]">{fmtAvg(acc.stats.dur_s)}</b></span>
            {#if acc.next?.task && acc.next.task !== '—'}<span>下次 {acc.next.label ?? acc.next.task} · {acc.next.at}</span>{/if}
          </div>
        </div>

        {#if acc.handling?.active}
          <div class="mb-3"><HandlingBar handling={acc.handling} /></div>
        {/if}

        {#if stream.aiDecisions.some((d) => d.acc === acc.id)}
          {@const ai = stream.aiDecisions.filter((d) => d.acc === acc.id)[0]}
          <div class="mb-2 text-[11.5px] text-[var(--violet)]">
            AI：{ai.ok ? ai.action : '未能判定'} · {Math.round(ai.confidence * 100)}% · {ai.reason || ai.error}
          </div>
        {/if}
        <div class="rounded-[var(--r)] border border-[var(--line)] bg-[var(--panel)] px-4 py-3 mb-3">
          <div class="flex items-baseline gap-2 min-w-0">
            <span class="text-[18px] font-semibold truncate">{currentTitle(acc)}</span>
            <span class="text-[12px] text-[var(--dim)] truncate">{currentStep(acc)}</span>
            <span class="ml-auto font-mono text-[10.5px] text-[var(--dim2)] shrink-0">{Math.round(acc.current.progress*100)}%</span>
          </div>
          <div class="mt-2 h-1.5 rounded bg-[var(--panel2)] overflow-hidden" role="progressbar"
            aria-valuenow={Math.round(acc.current.progress*100)} aria-valuemin="0" aria-valuemax="100">
            <div class="h-full bg-[var(--blue)] transition-all" style="width:{Math.round(acc.current.progress*100)}%"></div>
          </div>
        </div>

        <div class="rounded-[var(--r)] border border-[var(--line)] bg-[var(--panel)] p-4">
          <div class="flex items-center gap-2 mb-3 flex-wrap">
            <h2 class="text-[13px] font-medium">今日时间轴</h2>
            <span class="text-[11px] text-[var(--dim2)]">1 小时一格 · 一行一个任务</span>
          </div>
          {#key acc.id}
            <TimelineWaterfall
              runs={dayRuns}
              schedule={acc.schedule ?? []}
              stats={weekStats}
              current={acc.current}
              onopenlog={(task: string) => openLogsFor(task)}
              onopendetail={(rid: string) => openRunDetail(rid)}
              onopenhistory={(task: string) => openHistory(task)}
            />
          {/key}
        </div>

        <div class="mt-3 rounded-[var(--r)] border border-[var(--line)] bg-[var(--panel)] p-4">
          <div class="flex items-center gap-2 mb-2">
            <span class="text-[12px] text-[var(--dim2)]">最近日志</span>
            <div class="flex-1"></div>
            <button class="text-[11.5px] text-[var(--dim)] hover:text-[var(--text)]" onclick={() => openSheet('logs')}>打开日志 →</button>
          </div>
          {#if liveLines.length === 0}
            <div class="text-[12px] text-[var(--dim2)]">还没有日志；引擎跑起来后这里实时显示。</div>
          {:else}
            {#each liveLines.slice(0, 3) as l}
              <div class="flex gap-2 py-0.5 font-mono text-[11.5px] min-w-0">
                <span class="text-[var(--dim2)] shrink-0 w-16">{l.t}</span>
                <span class="text-[var(--blue)] shrink-0 max-w-[120px] truncate">{l.task_label ?? (l.task || '系统')}</span>
                <span class="flex-1 min-w-0 truncate text-[var(--dim)]">{l.text}</span>
              </div>
            {/each}
          {/if}
        </div>
      {:else if r.name === 'wizard'}
        <Wizard
          canCreate={stream.canCreateAccount}
          createReason={stream.envChecks?.accounts_create?.reason ?? ''}
          ondone={(id) => { void stream.resyncNow?.(); go(`#/a/${id}/overview`); }}
          onskip={() => go('#/wall')}
        />
      {/if}
    </main>
  </div>
</div>
