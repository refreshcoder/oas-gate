<script lang="ts">
  import { STATE_TEXT } from './lib/types';
  import type { Account } from './lib/types';
  import { createStream } from './lib/events.svelte';
  import { commands, API_BASE } from './lib/commands';
  import { windowFor, classify, pct, inWindow, toMin, fmt, statusText, statusClass, runsToBlocks } from './lib/timeline';
  import { layoutTicks, axisTicks, stepFor, gapPctFor, compactFor } from './lib/timeline.points';
  import { onMount } from 'svelte';
  import CommandPalette, { type Cmd } from './components/CommandPalette.svelte';
  import NotifDrawer from './components/NotifDrawer.svelte';
  import ShortcutSheet from './components/ShortcutSheet.svelte';
  import ConfigPanel from './components/ConfigPanel.svelte';
  import HistoryPanel from './components/HistoryPanel.svelte';
  import ScreenshotViewer from './components/ScreenshotViewer.svelte';
  import DebugPanel from './components/DebugPanel.svelte';
  import AiPanel from './components/AiPanel.svelte';
  import type { AiStatus } from './lib/types';
  import Wizard from './components/Wizard.svelte';
  import { isTypingTarget, modKey } from './lib/keys';
  import { groupByTask, sortGroups } from './lib/loggroup';
  import {
    upsertNotification, markAllRead, dismiss, whenText, issueActions,
    type Notification,
  } from './lib/notifications';
  import './app.css';

  let routeState = $state<{name:string;id?:string;tab?:string}>({name:'wall'});

  function route() { return routeState; }

  function parseHash(h:string) {
    const parts = h.replace(/^#\/?/, '').split('/').filter(Boolean);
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

  function reconnectAccount() {
    if (!acc) return;
    runAction(acc.id, acc.name, 'reconnect', '重连');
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

  function openNotifFor(n: Notification) {
    notifOpen = false;
    go(`#/a/${n.acc}/logs`);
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
      for (const [tab, label] of [['overview', '概览'], ['timeline', '时间轴'], ['logs', '日志'], ['config', '配置'], ['history', '历史']] as const) {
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

    // 1–5 切标签
    if (acc && e.key >= '1' && e.key <= '5') {
      const tabs = ['overview', 'timeline', 'logs', 'config', 'history'] as const;
      const t = tabs[Number(e.key) - 1];
      if (t) { e.preventDefault(); go(`#/a/${acc.id}/${t}`); }
      return;
    }

    // s 启停当前账号
    if (e.key === 's' && acc) { e.preventDefault(); toggleAccount(); return; }
  }

  onMount(() => {
    window.addEventListener('keydown', onKeydown);
    return () => window.removeEventListener('keydown', onKeydown);
  });

  /** 时间轴标记点的颜色（只承载语义，旁边必有文字） */
  function dotClass(st: string): string {
    if (st === 'ok') return 'bg-[var(--green)]';
    if (st === 'fail') return 'bg-[var(--red)]';
    if (st === 'running') return 'bg-[var(--blue)]';
    if (st === 'queued' || st === 'waiting') return 'bg-[var(--amber)]';
    return 'bg-[var(--dim2)]';
  }

  /** 聚合标记的代表色：一个桶里有失败就红，其次进行中 / 完成 / 计划 */
  function worstSt(list: { st: string }[]): string {
    if (list.some((b) => b.st === 'fail')) return 'fail';
    if (list.some((b) => b.st === 'running')) return 'running';
    if (list.some((b) => b.st === 'ok')) return 'ok';
    if (list.some((b) => b.st === 'queued' || b.st === 'waiting')) return 'waiting';
    return 'planned';
  }

  /** hover 展开聚合内容 —— 轴上合并、明细表逐条，信息不丢 */
  function tickTitle(tk: { block: { task: string; s: string; st: string }; count?: number; until?: string; merged?: { s: string; task: string; st: string }[] }): string {
    if (!tk.count || tk.count <= 1) {
      return `${tk.block.task} · ${tk.block.s} · ${statusText(tk.block.st)}`;
    }
    const lines = (tk.merged ?? []).slice(0, 8).map((b) => `${b.s} ${b.task} ${statusText(b.st)}`);
    if (tk.count > lines.length) lines.push(`…共 ${tk.count} 项`);
    return `${tk.block.s}–${tk.until} 共 ${tk.count} 项\n` + lines.join('\n');
  }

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

  /**
   * 时间轴上的「已执行」点。
   *
   * `acc.schedule` 只有引擎上报的**下次计划时刻**，跑过的任务一个都不在里面，
   * 所以只靠 schedule 的时间轴永远只有未来点。「今天跑了什么」只能去 /runs 拿。
   */
  let tlRuns = $state<any[]>([]);
  $effect(() => {
    const id = r.name === 'account' ? r.id : '';
    if (!id || r.tab !== 'timeline') return;
    let alive = true;
    fetch(`${API_BASE}/api/accounts/${id}/runs?days=1&limit=300`)
      .then((x) => (x.ok ? x.json() : []))
      .then((list) => { if (alive) tlRuns = Array.isArray(list) ? list : []; })
      .catch(() => { if (alive) tlRuns = []; });
    return () => { alive = false; };
  });

  /** 忽略当前处方卡片（后端清 last_error，否则下次刷新又回来） */
  async function dismissIssue(id: string) {
    try {
      await fetch(`${API_BASE}/api/accounts/${id}/issue/dismiss`, { method: 'POST' });
    } catch { /* 离线时仍本地清掉，下次快照会重新校准 */ }
    stream.patchAcc(id, (a) => ({ ...a, issue: undefined }));
  }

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

  let filter = $state<'all'|'run'|'need'>('all');
  let tlSpan = $state(18);
  /** 时间轴轨道实际像素宽度（用于自适应分行与刻度密度） */
  let trackW = $state(0);
  const nowMin = () => { const d = new Date(); return d.getHours() * 60 + d.getMinutes(); };
  function scrollToGroup(id: string) {
    const el = document.getElementById(id);
    if (el) el.scrollIntoView({ block: 'center', behavior: 'smooth' });
  }
  const filtered = $derived(accounts.filter(a => filter === 'all' ? true : filter === 'run' ? a.state === 'RUNNING' : a.state === 'NEEDS_HUMAN'));

  // log state
  let logQ = $state('');
  let logLv = $state('ALL');
  let logFollow = $state(true);
  /** 日志视图：按时间流水 / 按任务分组（UI-SPEC §4.4） */
  let logView = $state<'time' | 'task'>('time');
  /** 分组视图里展开了哪些任务 */
  let openGroups = $state<Set<string>>(new Set());

  const tabs = ['overview','timeline','logs','config','history'] as const;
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
    <div class="hidden md:flex gap-1.5 shrink-0">
      <button class="flex items-center gap-1.5 text-[12.5px] text-[var(--dim)] px-2 py-1 rounded-lg whitespace-nowrap hover:bg-[var(--panel)] hover:text-[var(--text)]" onclick={() => filter='run'}>
        ● <b class="text-[var(--text)] font-semibold font-mono">{running}</b> 运行中
      </button>
      <button class="flex items-center gap-1.5 text-[12.5px] text-[var(--dim)] px-2 py-1 rounded-lg whitespace-nowrap hover:bg-[var(--panel)] hover:text-[var(--text)]" onclick={() => filter='all'}>
        ◐ <b class="text-[var(--text)] font-semibold font-mono">{queued}</b> 排队
      </button>
      <button class="flex items-center gap-1.5 text-[12.5px] text-[var(--dim)] px-2 py-1 rounded-lg whitespace-nowrap hover:bg-[var(--panel)] hover:text-[var(--text)]" onclick={() => filter='need'}>
        ▲ <b class="text-[var(--text)] font-semibold font-mono">{need}</b> 需要你处理
      </button>
    </div>
    <div class="flex-1 min-w-4"></div>
    <button class="ghost shrink-0" onclick={openPalette} title="命令面板">
      <span class="kbd hidden sm:inline">{modKey()}K</span> 命令
    </button>
    <button
      class="relative px-2 py-1 rounded-lg border border-[var(--line)] bg-[var(--panel)] shrink-0"
      onclick={openNotifications}
      aria-label={unread ? `通知，${unread} 条未读` : '通知'}
      title="通知"
    >
      <span class="text-[13px]">🔔</span>
      {#if unread}
        <span class="absolute -top-1.5 -right-1.5 min-w-[16px] h-4 px-1 rounded-full bg-[var(--red)] text-[#2a0b0b] text-[10px] font-mono font-bold leading-4 text-center">{unread}</span>
      {/if}
    </button>
    <button
      class="hidden sm:flex items-center gap-1.5 text-[11.5px] px-2 py-1 rounded-md border whitespace-nowrap shrink-0 {aiStatus?.enabled ? 'border-[var(--violet)]/50 text-[var(--violet)] bg-[var(--violet)]/10' : 'border-[var(--line)] text-[var(--dim2)]'}"
      title="AI 托管设置"
      onclick={() => (aiOpen = true)}
    >
      <span class="w-1.5 h-1.5 rounded-full {aiStatus?.enabled ? 'bg-[var(--violet)]' : 'bg-[var(--dim2)]'}"></span>
      AI {aiStatus?.enabled ? (aiStatus.mode === 'auto' ? '自动执行' : '仅建议') : '未启用'}
    </button>
    <span
      class="text-[11.5px] px-2 py-0.5 rounded-md border whitespace-nowrap shrink-0 {stream.conn==='online'?'border-[#1f5a3a] text-[var(--green)]':stream.conn==='connecting'?'border-[var(--line2)] text-[var(--dim2)]':'border-[#4a3a1c] text-[var(--amber)]'}"
      title={stream.conn==='online'?'事件流已连接':stream.conn==='connecting'?'连接引擎中…':'离线快照'}
    >
      <span class="hidden sm:inline">{stream.conn==='online'?'事件流已连接':stream.conn==='connecting'?'连接引擎中…':'离线快照'}</span>
      <span class="sm:hidden" aria-hidden="true">{stream.conn==='online'?'●':stream.conn==='connecting'?'◐':'▲'}</span>
    </span>
    <span class="hidden sm:inline text-[12.5px] font-mono text-[var(--dim2)] min-w-[64px] text-right">{new Date().toLocaleTimeString('zh-CN',{hour12:false})}</span>
  </header>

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
        {#each accounts as a}
          <button class="w-full text-left px-2 py-1.5 rounded-lg hover:bg-[var(--panel2)] {a.id === r.id ? 'bg-[var(--panel2)]' : ''}" onclick={() => go('#/a/'+a.id+'/overview')}>
            <div class="flex items-center gap-2 text-[13px]">
              <span class="w-2 h-2 rounded-full {dotClass(a.state)}"></span>
              <span class="font-medium">{a.name}</span>
            </div>
            <div class="text-[11px] text-[var(--dim2)] ml-4 truncate">{STATE_TEXT[a.state]}</div>
          </button>
        {/each}
      </div>
    </aside>

    <!-- <820px：顶部横向账号 chips -->
    <div class="md:hidden fixed top-[52px] left-0 right-0 z-30 bg-[var(--panel)] border-b border-[var(--line)]">
      <div class="flex items-center gap-2 px-3 py-2 overflow-x-auto no-scrollbar">
        <button class="shrink-0 text-[11.5px] px-2 py-1 rounded-md border border-[var(--line)]"
          onclick={() => go('#/wall')}>← 全部</button>
        {#each accounts as a}
          <button class="shrink-0 flex items-center gap-1.5 text-[12.5px] px-2.5 py-1 rounded-md border
            {a.id === r.id ? 'border-[var(--blue)] bg-[var(--panel2)]' : 'border-[var(--line)]'}"
            onclick={() => go('#/a/'+a.id+'/overview')}>
            <span class="w-1.5 h-1.5 rounded-full {dotClass(a.state)}"></span>{a.name}
          </button>
        {/each}
      </div>
    </div>
    {/if}

    <main class="flex-1 overflow-y-auto p-3.5 sm:p-5 min-w-0 overflow-x-hidden">
      {#if r.name === 'wall'}
        <div class="mb-4 flex items-center justify-between">
          <h1 class="text-[19px] font-semibold">全部账号 ({filtered.length})</h1>
          <div class="flex gap-2">
            {#if stream.canControl}
              <button class="text-[12.5px] px-3 py-1.5 rounded-lg border border-[var(--line)] bg-[var(--panel)]" disabled={!stream.writable} onclick={startAll}>{Object.values(pending).some(p => p.includes('启动')) ? '启动中…' : '全部开始'}</button>
              <button class="text-[12.5px] px-3 py-1.5 rounded-lg border border-[var(--line)] bg-[var(--panel)]" disabled={!stream.writable} onclick={pauseAll}>{Object.values(pending).some(p => p.includes('停止')) ? '停止中…' : '全部暂停'}</button>
            {/if}
            <div class="flex gap-1 ml-2">
              {#each (['all','run','need'] as const) as f}
                <button class="text-[12px] px-2.5 py-1 rounded-md border border-[var(--line)] {filter===f?'bg-[var(--panel2)] text-[var(--text)]':'text-[var(--dim)]'}" onclick={() => filter=f}>
                  {f==='all'?'全部':f==='run'?'运行中':'需处理'}
                </button>
              {/each}
            </div>
          </div>
        </div>
        {#if filtered.length === 0}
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
            {:else}
              <div class="text-[14px] text-[var(--dim)]">当前筛选下没有账号</div>
              <button class="mt-2 text-[12px] px-2.5 py-1 rounded-md border border-[var(--line)] text-[var(--dim)]"
                onclick={() => (filter = 'all')}>显示全部</button>
            {/if}
          </div>
        {/if}
        <div class="grid gap-4 grid-cols-[repeat(auto-fill,minmax(min(100%,260px),1fr))]">
          {#each filtered as a}
            <div class="rounded-[var(--r)] border border-[var(--line)] bg-[var(--panel)] p-4 flex flex-col gap-2">
              <div class="flex items-center justify-between">
                <div class="flex items-center gap-2">
                  <span class="w-2.5 h-2.5 rounded-full {a.state==='RUNNING'?'bg-[var(--green)]':a.state==='NEEDS_HUMAN'?'bg-[var(--red)]':a.state==='QUEUED'?'bg-[var(--amber)]':'bg-[var(--dim2)]'}"></span>
                  <span class="font-semibold text-[15px]">{a.name}</span>
                  <span class="text-[12px] text-[var(--dim)]">{STATE_TEXT[a.state]}</span>
                </div>
                <button class="text-[12px] px-2.5 py-1 rounded-md bg-[var(--green)] text-[#0b2a1a] font-medium" onclick={() => { console.log('open clicked', a.id); go('#/a/'+a.id+'/overview'); showToast('已打开 '+a.name); }}>
                  打开
                </button>
              </div>
              <div class="text-[12px] text-[var(--dim2)]">{a.emu}</div>
              <div class="text-[13px] font-medium">{a.current.task}</div>
              <div class="text-[12px] text-[var(--dim)]">{a.current.step}</div>
              <div class="h-1.5 rounded bg-[var(--panel2)] overflow-hidden">
                <div class="h-full bg-[var(--blue)]" style="width:{Math.round(a.current.progress*100)}%"></div>
              </div>
              <div class="text-[11px] font-mono text-[var(--dim2)]">下次 {a.next.task} · {a.next.at}</div>
              {#if a.issue}
                <div class="mt-1 p-2 rounded-lg border border-[var(--red)]/40 bg-[rgba(248,113,113,.06)] text-[12px]">
                  <div class="font-medium text-[var(--red)]">{a.issue.title}</div>
                  <div class="text-[var(--dim)]">{a.issue.desc}</div>
                  <div class="mt-1.5 flex gap-1.5">
                    {#if stream.canControl}
                      <button class="text-[11.5px] px-2 py-0.5 rounded bg-[var(--green)] text-[#0b2a1a] font-medium" disabled={!stream.writable || !!isPending(acc?.id ?? '')} onclick={reconnectAccount}>{isPending(acc?.id ?? '') === '重连…' ? '重连中…' : '重连模拟器'}</button>
                      <button class="text-[11.5px] px-2 py-0.5 rounded bg-[var(--panel2)] border border-[var(--line)]">跳过该实例</button>
                    {/if}
                    {#if stream.canScreenshot}
                      <button class="text-[11.5px] px-2 py-0.5 rounded bg-[var(--panel2)] border border-[var(--line)]"
                        onclick={() => openScreenshot(acc.id)}>看截图</button>
                    {/if}
                    <button class="text-[11.5px] px-2 py-0.5 rounded bg-[var(--panel2)] border border-[var(--line)] text-[var(--dim)]"
                      title="只清掉这张卡片，不影响任务"
                      onclick={() => dismissIssue(a.id)}>忽略</button>
                  </div>
                </div>
              {/if}
            </div>
          {/each}
        </div>
      {:else if r.name === 'account' && acc}
        <div class="mb-3">
          <div class="flex items-center gap-3 mb-1">
            <h1 class="text-[22px] font-semibold">{acc.name}</h1>
            <span class="flex items-center gap-1.5 text-[13px] text-[var(--dim)]">
              <span class="w-2 h-2 rounded-full {acc.state==='RUNNING'?'bg-[var(--green)]':acc.state==='NEEDS_HUMAN'?'bg-[var(--red)]':acc.state==='QUEUED'?'bg-[var(--amber)]':'bg-[var(--dim2)]'}"></span>
              {STATE_TEXT[acc.state]}
            </span>
            <div class="flex-1 min-w-4"></div>
            {#if stream.canControl}
              <button class="text-[12.5px] px-3 py-1.5 rounded-lg bg-[var(--panel2)] border border-[var(--line)] disabled:opacity-50"
                disabled={!stream.writable || !!isPending(acc.id)} onclick={toggleAccount}>
                {isPending(acc.id) ?? (acc?.state === 'RUNNING' || acc?.state === 'PREPARING' || acc?.state === 'QUEUED' ? '暂停' : '开始')}
              </button>
            {/if}
          </div>
          <div class="text-[12px] text-[var(--dim2)]">{acc.emu} · 今日完成 {acc.stats.done} 项{accStatsRate(acc) !== null ? ' · 成功率 ' + accStatsRate(acc) + '%' : ''}</div>
        </div>

        <nav class="flex gap-1 mb-4 border-b border-[var(--line)] overflow-x-auto no-scrollbar whitespace-nowrap">
          {#each tabs as t}
            <button class="shrink-0 px-3 py-2 text-[13px] border-b-2 {r.tab===t?'border-[var(--blue)] text-[var(--text)]':'border-transparent text-[var(--dim)]'}" onclick={() => go('#/a/'+acc.id+'/'+t)}>
              {t==='overview'?'概览':t==='timeline'?'时间轴':t==='logs'?'日志':t==='config'?'配置':'历史'}
            </button>
          {/each}
        </nav>

        {#if r.tab === 'overview'}
          <div class="grid gap-4 grid-cols-1 xl:grid-cols-[1fr_320px]">
            <div class="space-y-4 min-w-0">
              <div class="rounded-[var(--r)] border border-[var(--line)] bg-[var(--panel)] p-5">
                <div class="text-[12px] text-[var(--dim2)] mb-1">现在在做什么</div>
                <div class="text-[26px] font-semibold leading-tight">{acc.current.task}</div>
                <div class="text-[13px] text-[var(--dim)] mt-1">{acc.current.step}</div>
                <div class="mt-3 h-2 rounded bg-[var(--panel2)] overflow-hidden">
                  <div class="h-full bg-[var(--blue)] transition-all" style="width:{Math.round(acc.current.progress*100)}%"></div>
                </div>
                <div class="mt-1 text-[11px] font-mono text-[var(--dim2)]">{Math.round(acc.current.progress*100)}%</div>
              </div>
              {#if acc.issue}
                <div class="rounded-[var(--r)] border border-[var(--red)] bg-[rgba(248,113,113,.06)] p-4">
                  <div class="font-semibold text-[var(--red)] mb-1">! {acc.issue.title}</div>
                  <div class="text-[13px] text-[var(--dim)] mb-3">{acc.issue.desc}</div>
                  <div class="flex flex-wrap gap-2">
                    {#each issueActions(acc.issue.code, acc.issue.actions, { control: stream.canControl, screenshot: stream.canScreenshot }) as act}
                      <button
                        title={act.why || undefined}
                        class="text-[12px] px-3 py-1.5 rounded-md disabled:opacity-40 disabled:cursor-not-allowed {act.primary
                          ? 'bg-[var(--green)] text-[#0b2a1a] font-medium'
                          : 'bg-[var(--panel2)] border border-[var(--line)]'}"
                        disabled={!act.enabled || (act.needsControl && (!stream.writable || !!isPending(acc?.id ?? '')))}
                        onclick={() => (act.id === 'view_screenshot'
                          ? openScreenshot(acc.id)
                          : runAction(acc.id, acc.name, act.id, acc.issue?.title ?? ''))}
                      >{isPending(acc?.id ?? '') === `${act.label}…` ? `${act.label}中…` : act.label}</button>
                    {/each}

                    {#if acc.issue.history_hint}
                      <!-- 第 4 个动作：基于历史归因。样本不足时后端不给这个字段 -->
                      <button
                        title="按历史记录，这个动作最可能解决当前问题"
                        class="text-[12px] px-3 py-1.5 rounded-md border border-dashed border-[var(--violet)]/50 text-[var(--violet)] disabled:opacity-40"
                        disabled={!stream.canControl || !stream.writable}
                        onclick={() => runAction(acc.id, acc.name, acc.issue!.history_hint!.action, '按历史建议处置')}
                      >{acc.issue.history_hint.text}</button>
                    {/if}

                    <button
                      title="只清掉这张卡片（不动历史记录和通知）；任务真再出错会重新出现"
                      class="text-[12px] px-3 py-1.5 rounded-md border border-[var(--line)] text-[var(--dim)] hover:text-[var(--text)]"
                      onclick={() => dismissIssue(acc.id)}
                    >忽略</button>
                  </div>
                </div>
              {/if}
              <div class="rounded-[var(--r)] border border-[var(--line)] bg-[var(--panel)] p-4">
                <div class="text-[12px] text-[var(--dim2)] mb-2">接下来做什么</div>
                <div class="flex flex-wrap gap-2">
                  {#each acc.queue as q}
                    <span class="text-[12px] px-2.5 py-1 rounded-md bg-[var(--panel2)] border border-[var(--line)]">{q.task} <span class="text-[var(--dim2)]">· {q.eta}</span></span>
                  {/each}
                  {#if acc.queue.length===0}<span class="text-[12px] text-[var(--dim2)]">暂无</span>{/if}
                </div>
              </div>
            </div>
            <aside class="space-y-4">
              <div class="rounded-[var(--r)] border border-[var(--line)] bg-[var(--panel)] p-4">
                <div class="text-[12px] text-[var(--dim2)] mb-2">健康</div>
                {#if acc.health.length === 0}
                  <div class="text-[12px] text-[var(--dim2)]">还没有运行记录</div>
                {/if}
                {#each acc.health as h}
                  <div class="flex items-center justify-between text-[12.5px] py-1 border-b border-[var(--line)] last:border-0">
                    <span class="text-[var(--dim)]">{h[0]}</span>
                    <span class="font-mono {h[2]==='ok' ? 'text-[var(--green)]'
                      : h[2]==='dim' ? 'text-[var(--dim2)]'
                      : 'text-[var(--amber)]'}">{h[1]}</span>
                  </div>
                {/each}
              </div>
              {#if stream.aiDecisions.filter((d) => d.acc === acc.id).length}
                {@const myAi = stream.aiDecisions.filter((d) => d.acc === acc.id).slice(0, 3)}
                <div class="rounded-[var(--r)] border border-[var(--violet)]/40 bg-[var(--violet)]/5 p-4">
                  <div class="flex items-center gap-1.5 mb-2">
                    <span class="text-[12px] text-[var(--violet)]">AI 托管</span>
                    <span class="text-[10px] px-1.5 py-0.5 rounded bg-[var(--violet)]/20 text-[var(--violet)]">
                      {myAi[0].mode === 'auto' ? '自动执行' : '仅建议'}
                    </span>
                  </div>
                  {#each myAi as d}
                    <div class="text-[11.5px] py-1.5 border-b border-[var(--line)] last:border-0">
                      <div class="flex items-center gap-1.5">
                        {#if d.ok}
                          <span class="text-[var(--green)]">建议：{d.action}</span>
                          <span class="font-mono text-[10px] text-[var(--dim2)]">{Math.round(d.confidence * 100)}%</span>
                        {:else}
                          <span class="text-[var(--amber)]">未能判定</span>
                        {/if}
                        <span class="font-mono text-[10px] text-[var(--dim2)]">{d.code}</span>
                        {#if d.images}
                          <span class="text-[10px] text-[var(--dim2)]">· 截图 {d.images} 张</span>
                        {/if}
                      </div>
                      <div class="text-[10.5px] text-[var(--dim2)] mt-0.5 break-words">
                        {d.reason || d.error}
                      </div>
                    </div>
                  {/each}
                </div>
              {/if}
              <div class="rounded-[var(--r)] border border-[var(--line)] bg-[var(--panel)] p-4">
                <div class="text-[12px] text-[var(--dim2)] mb-2">状态迁移（最近 5 次）</div>
                {#each acc.transitions as tr}
                  <div class="text-[11.5px] py-1.5 border-b border-[var(--line)] last:border-0">
                    <div class="flex items-center gap-1.5">
                      <span class="font-mono text-[var(--dim2)]">{tr.t}</span>
                      <span class="text-[var(--dim)]">{tr.from} → {tr.to}</span>
                    </div>
                    <div class="text-[var(--dim2)] mt-0.5">by {tr.by} · {tr.why}</div>
                  </div>
                {/each}
              </div>
            </aside>
          </div>
        {:else if r.tab === 'timeline'}
          {@const win = windowFor(tlSpan, nowMin())}
          {@const executed = runsToBlocks(tlRuns)}
          {@const g = classify([...executed, ...(acc.schedule as any)], win)}
          {@const gap = gapPctFor(trackW)}
          {@const compact = compactFor(trackW)}
          {@const lay = layoutTicks(g.inWindow as any, win, gap, 85)}
          {@const step = stepFor(win)}
          {@const axis = axisTicks(win, step).filter((t, i) => compact ? i % 2 === 0 : true)}
          <div class="rounded-[var(--r)] border border-[var(--line)] bg-[var(--panel)] p-4">
            <div class="flex items-center gap-2 mb-3 flex-wrap">
              <div class="text-[13px] font-medium">今天 · {fmt(win[0])} – {fmt(win[1])}</div>
              {#if executed.length}
                <span class="text-[11px] text-[var(--dim2)]">已执行 {executed.length} 项</span>
              {/if}
              {#if g.pastEarly.length}
                <button class="text-[11px] px-1.5 py-0.5 rounded bg-[var(--panel2)] text-[var(--dim)] hover:text-[var(--text)]"
                  onclick={() => scrollToGroup('grp-early')}>→ 今日凌晨 {g.pastEarly.length} 项</button>
              {/if}
              {#if g.future.length}
                <button class="text-[11px] px-1.5 py-0.5 rounded bg-[var(--panel2)] text-[var(--dim)] hover:text-[var(--text)]"
                  onclick={() => scrollToGroup('grp-future')}>→ 之后 {g.future.reduce((n, x) => n + x.blocks.length, 0)} 项</button>
              {/if}
              <div class="flex-1"></div>
              <div class="flex gap-1 items-center">
                <!-- now 出窗时给一条回程路，否则用户看不到"现在"在哪 -->
                {#if !inWindow(nowMin(), win)}
                  <button class="text-[11px] px-2 py-0.5 rounded border border-[var(--red)]/50 text-[var(--red)] hover:bg-[var(--red)]/10"
                    onclick={() => { tlSpan = 6; }}
                    title="当前时刻不在这个窗口内，切到 6 小时窗口（以现在为中心）"
                  >→ 回到当前</button>
                {/if}
                {#each [6, 12, 18] as sp}
                  <button class="text-[11.5px] px-2 py-0.5 rounded border border-[var(--line)] {tlSpan === sp ? 'bg-[var(--panel2)] text-[var(--text)]' : 'text-[var(--dim)]'}"
                    onclick={() => tlSpan = sp}>{sp}h</button>
                {/each}
              </div>
            </div>

            <div
              bind:clientWidth={trackW}
              class="relative bg-[var(--panel2)] rounded px-1 py-1 overflow-x-auto overflow-y-hidden no-scrollbar"
              style="height:{(28 + lay.lanes * 20)}px;min-width:0">
              <!-- 时刻网格 -->
              {#each axis as t}
                <div class="absolute top-0 bottom-4 w-px bg-[var(--line)]/60" style="left:{t.x}%"></div>
                <div class="absolute bottom-0 text-[9.5px] font-mono text-[var(--dim2)]"
                  style="left:{t.x}%;{t.x < 3 ? '' : t.x > 97 ? 'transform:translateX(-100%)' : 'transform:translateX(-50%)'}">{fmt(t.min)}</div>
              {/each}

              <!-- 当前时刻线：now 在窗口外时不画线（画了会贴边误导），
                   改为右上角出现「回到当前」按钮 -->
              {#if inWindow(nowMin(), win)}
                <div class="absolute top-0 bottom-4 w-px bg-[var(--red)]" style="left:{pct(nowMin(), win)}%"></div>
                <div class="absolute top-0 text-[9px] font-mono text-[var(--red)]"
                  style="left:{pct(nowMin(), win)}%;{pct(nowMin(), win) > 90 ? 'transform:translateX(-100%)' : 'transform:translateX(2px)'}">now</div>
              {/if}

              <!-- 时刻标记：不做宽度，只标位置 -->
              {#each lay.ticks as tk}
                <div class="absolute flex items-center gap-1 whitespace-nowrap text-[10.5px] leading-none"
                  style="left:{tk.x}%;top:{(4 + tk.lane * 20)}px;{tk.flip ? 'transform:translateX(-100%)' : ''}"
                  title={tickTitle(tk)}>
                  <span class="w-1.5 h-1.5 rounded-full shrink-0 {dotClass(worstSt(tk.merged))}"></span>
                  <span class="font-mono text-[var(--dim2)]">{tk.block.s}{tk.until ? `–${tk.until}` : ''}</span>
                  {#if tk.count > 1}
                    <span class="text-[var(--dim)]">×{tk.count}</span>
                  {:else if !compact}
                    <span class="text-[var(--dim)] max-w-[150px] truncate">{tk.block.task}</span>
                  {/if}
                </div>
              {/each}
            </div>
            <div class="mt-2 flex flex-wrap gap-3 text-[11px] text-[var(--dim2)]">
              <span><i class="inline-block w-2 h-2 rounded-full bg-[var(--green)] mr-1"></i>完成</span>
              <span><i class="inline-block w-2 h-2 rounded-full bg-[var(--red)] mr-1"></i>失败</span>
              <span><i class="inline-block w-2 h-2 rounded-full bg-[var(--blue)] mr-1"></i>进行中</span>
              <span><i class="inline-block w-2 h-2 rounded-full bg-[var(--amber)] mr-1"></i>排队</span>
              <span><i class="inline-block w-2 h-2 rounded-full bg-[var(--dim2)] mr-1"></i>计划</span>
              <span><i class="inline-block w-px h-2 bg-[var(--red)] mr-1"></i>当前时刻</span>
            </div>
            <div class="mt-1 text-[11.5px] text-[var(--dim2)]">
              点击任一行可在日志中定位该任务 · 轴上 <span class="font-mono">×N</span> 表示这段时间内执行了 N 次（逐条见下方明细）
            </div>
          </div>

          <div class="mt-3 rounded-[var(--r)] border border-[var(--line)] bg-[var(--panel)] p-4">
            <div class="flex flex-wrap items-baseline gap-x-2 gap-y-0.5 mb-2">
              <div class="text-[13px] font-medium shrink-0">计划明细</div>
              <div class="text-[11px] text-[var(--dim2)]">时刻为引擎上报的计划开始时间；引擎不提供时长，故不显示区间</div>
            </div>

            {#if g.undetermined.length}
              <div class="mb-3">
                <div class="text-[11.5px] text-[var(--amber)] mb-1">未定（排队中，还没有下发时刻）</div>
                {#each g.undetermined as b}
                  <div class="flex items-center gap-3 text-[12.5px] py-1 border-b border-[var(--line)] last:border-0">
                    <span class="flex-1">{b.task}</span>
                    <span class="font-mono text-[var(--dim2)]">{b.eta || b.s || '—'}</span>
                    <span class="text-[11px] px-1.5 py-0.5 rounded {statusClass(b.st)}">{statusText(b.st)}</span>
                  </div>
                {/each}
              </div>
            {/if}

            {#if g.pastEarly.length}
              <div id="grp-early" class="mb-3">
                <div class="text-[11.5px] text-[var(--dim2)] mb-1">今日凌晨（窗口前）</div>
                {#each g.pastEarly as b}
                  <div class="flex items-center gap-3 text-[12.5px] py-1 border-b border-[var(--line)] last:border-0">
                    <span class="flex-1">{b.task}</span>
                    <span class="font-mono text-[var(--dim2)]">{b.s}</span>
                    <span class="text-[11px] px-1.5 py-0.5 rounded {statusClass(b.st)}">{statusText(b.st)}</span>
                  </div>
                {/each}
              </div>
            {/if}

            {#if g.inWindow.length}
              <div class="mb-3">
                <div class="text-[11.5px] text-[var(--dim2)] mb-1">今日窗口内</div>
                {#each g.inWindow as b}
                  <div class="flex items-center gap-3 text-[12.5px] py-1 border-b border-[var(--line)] last:border-0">
                    <span class="flex-1">{b.task}</span>
                    <span class="font-mono text-[var(--dim2)]">{b.s}</span>
                    <span class="text-[11px] px-1.5 py-0.5 rounded {statusClass(b.st)}">{statusText(b.st)}</span>
                  </div>
                {/each}
              </div>
            {/if}

            {#if g.future.length}
              <div id="grp-future">
                {#each g.future as f}
                  <div class="mb-3">
                    <div class="text-[11.5px] text-[var(--dim2)] mb-1">{f.day}</div>
                    {#each f.blocks as b}
                      <div class="flex items-center gap-3 text-[12.5px] py-1 border-b border-[var(--line)] last:border-0">
                        <span class="flex-1">{b.task}</span>
                        <span class="font-mono text-[var(--dim2)]">{b.s}</span>
                        <span class="text-[11px] px-1.5 py-0.5 rounded {statusClass(b.st)}">{statusText(b.st)}</span>
                      </div>
                    {/each}
                  </div>
                {/each}
              </div>
            {/if}

            {#if !g.undetermined.length && !g.pastEarly.length && !g.inWindow.length && !g.future.length}
              <div class="text-[12px] text-[var(--dim2)]">今天还没有排程。开启调度后，计划会出现在这里。</div>
            {/if}
          </div>
        {:else if r.tab === 'logs'}
          <div class="rounded-[var(--r)] border border-[var(--line)] bg-[var(--panel)] p-4">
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
              <select class="text-[12.5px] px-2 py-1.5 rounded-lg bg-[var(--panel2)] border border-[var(--line)]" bind:value={logLv}>
                {#each ['ALL','INFO','WARN','ERROR','DEBUG'] as lv}<option>{lv}</option>{/each}
              </select>
              <button class="text-[12px] px-2.5 py-1.5 rounded-lg border border-[var(--line)] {logFollow?'bg-[var(--panel2)]':'text-[var(--dim2)]'}" onclick={() => logFollow = !logFollow}>跟随</button>
            </div>
            {#if liveLines.length}
              <div class="mb-2 text-[11px] text-[var(--dim2)]">引擎实时事件（来自 gateway）：{liveLines.length} 条</div>
              <div class="font-mono text-[12px] space-y-0.5 max-h-[35vh] overflow-y-auto mb-3 border border-[var(--line)] rounded-lg p-2">
                {#each liveLines as l}
                  <div class="flex gap-2 py-0.5 px-1 rounded hover:bg-[var(--panel2)]">
                    <span class="text-[var(--dim2)] w-16 shrink-0">{l.t}</span>
                    <span class="w-12 shrink-0 {l.lv==='error'?'text-[var(--red)]':l.lv==='warn'?'text-[var(--amber)]':'text-[var(--green)]'}">{l.lv}</span>
                    <span class="flex-1 break-all">{l.text}</span>
                  </div>
                {/each}
              </div>
            {/if}
            {#if logView === 'task'}
              <!-- 按任务分组：先看"哪个任务有问题"，再展开细节 -->
              {@const filteredLogs = liveLines.filter(l => (logLv==='ALL'||l.lv.toUpperCase()===logLv) && (!logQ || l.text.includes(logQ) || (l.task||'').includes(logQ)))}
              {@const groups = sortGroups(groupByTask(filteredLogs))}
              <div class="space-y-1 max-h-[60vh] overflow-y-auto">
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
                      <span class="text-[var(--dim2)] text-[10px] w-3 shrink-0">{open ? '▾' : '▸'}</span>
                      <span class="text-[12px] flex-1 min-w-0 truncate">{g.task}</span>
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
            <div class="font-mono text-[12px] space-y-0.5 max-h-[60vh] overflow-y-auto">
              {#if liveLines.length === 0}
                <div class="text-[12px] text-[var(--dim2)] py-4 text-center">
                  还没有日志。引擎运行时这里会实时显示。
                </div>
              {/if}
              {#each liveLines.filter(l => (logLv==='ALL'||l.lv.toUpperCase()===logLv) && (!logQ || l.text.includes(logQ) || (l.task||'').includes(logQ))) as l}
                <!-- 小屏隐藏任务列（改为行内第二行），见 UI-SPEC §7 -->
                <div class="flex flex-wrap gap-x-2 gap-y-0 py-0.5 px-1 rounded hover:bg-[var(--panel2)]">
                  <span class="text-[var(--dim2)] w-16 shrink-0">{l.t}</span>
                  <span class="w-12 shrink-0 {l.lv==='error'?'text-[var(--red)]':l.lv==='warn'?'text-[var(--amber)]':l.lv==='debug'?'text-[var(--dim2)]':'text-[var(--green)]'}">{l.lv}</span>
                  <span class="hidden sm:inline text-[var(--blue)] w-28 shrink-0 truncate">{l.task}</span>
                  <span class="flex-1 min-w-0 break-words">
                    <span class="sm:hidden text-[var(--blue)] mr-1.5">[{l.task}]</span>{l.text}{#if l.rep && l.rep>1}<span class="text-[var(--dim2)]"> ×{l.rep}</span>{/if}
                  </span>
                </div>
              {/each}
            </div>
            {/if}
          </div>
        {:else if r.tab === 'config'}
          <ConfigPanel aid={acc.id} accName={acc.name} onpublish={showToast}
            canWrite={stream.canWriteConfig} canHotload={stream.canHotload}
            writeReason={stream.envChecks?.config_write?.reason ?? ''} />
        {:else if r.tab === 'history'}
          <HistoryPanel aid={acc.id} onpublish={showToast} />
        {/if}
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
