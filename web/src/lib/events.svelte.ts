import type { Account, State } from './types';

// 同源相对路径（由 Vite /api 代理转发），见 commands.ts 的说明
const API = import.meta.env.VITE_API || '';
/** 浏览器里用当前页面协议；SSR/测试环境退回 http */
const HTTP_BASE = API || (typeof location !== 'undefined' ? location.origin : 'http://localhost:8765');

export type Conn = 'connecting' | 'online' | 'offline';

/** WS snapshot / REST 都返回完整账号投影 + 同步用的 last_seq */
interface SnapshotAcc extends Account { last_seq: number }

export function createStream() {
  /**
   * 初始为空，不再预填 mock。
   *
   * 曾经用 `[...ACCOUNTS]` 打底，结果是：gateway 挂掉时页面显示「离线快照」，
   * 却仍然列出「大天狗/小号A/小号B」三个看起来真实的账号和进度条——
   * 用户会以为它们在跑。空列表 + 明确的离线提示才是诚实的。
   */
  let accounts = $state<Account[]>([]);
  /** 是否曾成功连上过（区分"还没加载"和"连不上"） */
  let loaded = $state(false);
  let conn = $state<Conn>('connecting');
  let serverTime = $state<string>('');
  let syncedCount = $state(0);
  /** 连接诊断：点击顶栏连接状态时展示，不用再靠猜 */
  let lastError = $state('');
  let attempts = $state(0);
  let nextRetryMs = $state(0);
  let connectedAt = $state(0);
  /**
   * 原始事件环形缓冲（最近 200 条），仅供调试面板（⌘⇧D）查看。
   * 不进主路径：正常界面不读它，避免为调试功能增加日常开销。
   */
  let rawEvents = $state<any[]>([]);

  let logLines = $state<{ acc: string; t: string; lv: string; text: string; task: string }[]>([]);
  /**
   * 本机真实可用的能力（gateway 探测后给）。
   * 初始为空：在探测回来之前**不显示写操作按钮**，避免闪一下又消失。
   */
  let capabilities = $state<string[]>([]);
  /** 各项能力的详细原因，用于 tooltip / 说明 */
  let envChecks = $state<Record<string, { ok: boolean; reason: string }>>({});
  let actionResults = $state<{ acc: string; action: string; ok: boolean; reason: string; at: number }[]>([]);
  /** AI 托管的决策记录（最近若干条） */
  let aiDecisions = $state<{ acc: string; code: string; action: string | null; reason: string;
    confidence: number; ok: boolean; error: string; mode: string; images: number; at: number }[]>([]);
  /** 最近 error 事件（通知中心的源） */
  let errorEvents = $state<{ acc: string; code: string; hint: string; seq: number; actions: string[] }[]>([]);
  let repairEvents = $state<{ acc: string; code: string; channel: string; status: string; at: number }[]>([]);

  let ws: WebSocket | null = null;
  let reconnectTimer: any = null;
  let retryMs = 2000;
  const seqs: Record<string, number> = {};

  /** 把服务端账号对象转成本地 Account（补齐前端需要的默认字段） */
  function mergeAccount(s: any): Account {
    const prev = accounts.find((a) => a.id === s.id);
    return {
      id: s.id,
      name: s.name ?? s.id,
      emu: s.emu ?? '—',
      state: s.state ?? prev?.state ?? 'IDLE',
      current: s.current
        ? { ...(prev?.current ?? { task: '—', step: '等待事件', progress: 0, startedAt: 0 }), ...s.current }
        : prev?.current ?? { task: '—', step: '等待事件', progress: 0, startedAt: 0 },
      queue: s.queue ?? prev?.queue ?? [],
      next: s.next ?? prev?.next ?? { task: '—', at: '—' },
      // ── 以下字段必须**优先用服务端值** ──
      // 曾经写 `prev?.x ?? []`，服务端给了也全被丢掉，导致：
      //   health 卡片永远空白、transitions 永远空、日志页无内容。
      // 规则：服务端有就用服务端的，没有才退回本地缓存。
      health: s.health ?? prev?.health ?? [],
      transitions: s.transitions ?? prev?.transitions ?? [],
      // logs 由实时事件流（store.logLines）提供，不走快照
      logs: prev?.logs ?? [],
      schedule: s.schedule ?? prev?.schedule ?? [],
      stats: s.stats ?? prev?.stats ?? { done: 0, ok: 0, fail: 0, avg: '—' },
      // history 属于「历史页」，由 HistoryPanel 自己拉，不在账号快照里
      history: prev?.history ?? [],
      issue: s.issue !== undefined ? s.issue : prev?.issue,
      handling: s.handling !== undefined ? s.handling : prev?.handling,
      interaction_paused: s.interaction_paused ?? prev?.interaction_paused ?? false,
    };
  }

  function patchAcc(id: string, fn: (a: Account) => Account) {
    accounts = accounts.map(a => (a.id === id ? fn({ ...a }) : a));
  }

  function applyEvent(evt: any) {
    rawEvents = [evt, ...rawEvents].slice(0, 200);
    const acc = evt.acc;
    if (typeof evt.seq === 'number') {
      const prev = seqs[acc] ?? 0;
      if (evt.seq > prev + 1 && prev > 0) resync();
      seqs[acc] = evt.seq;
    }
    const d = evt.data || {};
    const clock = new Date().toLocaleTimeString('zh-CN', { hour12: false });
    switch (evt.type) {
      case 'state.changed':
        patchAcc(acc, a => ({ ...a, state: d.to as State }));
        break;
      case 'task.started':
        // startedAt 必须是真实起点，否则时间轴画不出"运行中"的条。
        // 优先事件自身 ts（tap 带的 OAS 时间），退回本地接收时刻。
        patchAcc(acc, a => ({
          ...a,
          current: {
            ...a.current,
            task: d.task,
            progress: 0,
            startedAt: Date.parse(String(evt.ts || '')) || Date.now(),
          },
        }));
        break;
      case 'task.step': {
        // tap 的 step 不带 progress（OAS 日志无法可靠推导），保留原进度
        const prog = typeof d.progress === 'number' ? d.progress : undefined;
        const label = d.collapsed && d.collapsed > 1 ? `${d.step} ×${d.collapsed}` : d.step;
        patchAcc(acc, a => ({
          ...a,
          current: { ...a.current, step: label, progress: prog ?? a.current.progress },
        }));
        break;
      }
      case 'schedule.changed': {
        // OAS 的 get_schedule_data() -> 时间轴用的 {task,s,e,st,day}
        const raw = d as { running?: any; pending?: any[]; waiting?: any[] };
        const next: any[] = [];
        const push = (it: any, st: string) => {
          if (!it?.name) return;
          const t = new Date(String(it.next_run).replace(' ', 'T'));
          if (isNaN(t.getTime())) return;
          const now = new Date();
          const sameDay = t.toDateString() === now.toDateString();
          const tomorrow = new Date(now.getTime() + 86400000).toDateString() === t.toDateString();
          const mins = t.getHours() * 60 + t.getMinutes();
          const hh = (n: number) => String(Math.floor(n / 60) % 24).padStart(2, '0') + ':' + String(n % 60).padStart(2, '0');
          // 只给起始时刻：OAS 不提供时长，伪造 e 会误导（见 UI-SPEC §12）
          next.push({
            task: it.name,
            // 服务端 schedule.changed 已补 label/task_label；直接透传，
            // 否则服务端数据更新后时间轴会退回英文 task 名。
            label: String(it.label || it.task_label || it.name),
            s: hh(mins),
            st,
            day: sameDay ? '今天' : tomorrow ? '明日' : `${t.getMonth() + 1}-${t.getDate()}`,
            next_run: String(it.next_run),
          });
        };
        push(raw.running, 'running');
        (raw.pending || []).forEach((p) => push(p, 'planned'));
        (raw.waiting || []).forEach((w) => push(w, 'waiting'));
        next.sort((a, b) => a.s.localeCompare(b.s));
        patchAcc(acc, a => ({ ...a, schedule: next }));
        break;
      }
      case 'error':
        errorEvents = [
          { acc, code: d.code || 'UNKNOWN', hint: d.hint || '', seq: evt.seq ?? 0, actions: d.actions || [] },
          ...errorEvents,
        ].slice(0, 50);
        break;
      case 'interaction.changed':
        patchAcc(acc, a => ({ ...a, interaction_paused: !!d.paused }));
        break;
      case 'error.repair':
        repairEvents = [{
          acc, code: d.code || 'UNKNOWN', channel: d.channel || '',
          status: d.status || '', at: Date.now(),
        }, ...repairEvents].slice(0, 50);
        patchAcc(acc, a => ({
          ...a,
          issue: a.issue ? { ...a.issue, repair: {
            channel: d.channel || a.issue.repair?.channel || '',
            status: d.status || '', detail: d.detail || '', at: d.at,
          } } : a.issue,
        }));
        break;
      case 'error.handling':
        patchAcc(acc, a => ({
          ...a,
          handling: {
            active: !!d.active, stage: d.stage || '', progress: Number(d.progress || 0),
            source: d.source || 'gateway', detail: d.detail || '',
            channel: d.channel || '', started_at: d.started_at, updated_at: d.updated_at,
          },
        }));
        break;
      case 'ai.decision':
        aiDecisions = [{
          acc, code: d.code ?? '', action: d.action ?? null, reason: d.reason ?? '',
          confidence: d.confidence ?? 0, ok: !!d.ok, error: d.error ?? '',
          mode: d.mode ?? 'report', images: d.images ?? 0, at: Date.now(),
        }, ...aiDecisions].slice(0, 30);
        break;
      case 'action.result':
        // 动作真正生效/失败的结论（202 只是受理）
        actionResults = [
          { acc, action: d.action, ok: !!d.ok, reason: d.reason || '', at: Date.now() },
          ...actionResults,
        ].slice(0, 20);
        break;
      case 'log':
        // task 由 tap 补上（按任务分组视图依赖它）；早期事件没有则为空
        logLines = [{
          acc, t: clock, lv: d.level || 'info', text: d.text,
          task: d.task || '',
          task_label: d.task_label || '',
        }, ...logLines].slice(0, 500);
        break;
    }
  }

  function connect() {
    if (typeof WebSocket === 'undefined') { conn = 'offline'; return; }
    try {
      ws = new WebSocket(HTTP_BASE.replace(/^http/, 'ws') + '/api/stream');
    } catch { scheduleReconnect(); return; }
    ws.onopen = () => {
      conn = 'online'; retryMs = 2000; attempts = 0; lastError = '';
      nextRetryMs = 0; connectedAt = Date.now();
      ws?.send(JSON.stringify({ type: 'hello', v: 1, client: '0.1.0' }));
    };
    ws.onmessage = (e) => {
      let msg: any;
      try { msg = JSON.parse(e.data); } catch { return; }
      if (msg.type === 'snapshot') {
        serverTime = msg.server_time;
        capabilities = msg.capabilities || [];
        envChecks = msg.checks || {};
        // 与 REST 走**同一个** mergeAccount。之前这里手写 patchAcc 只合并
        // state/current/stats/schedule 四个字段，把 issue/health/transitions/queue
        // 全丢了 —— 断线重连后处方卡片和健康面板会停在旧值。
        // 这是「服务端给了但前端丢弃」的第四次，别再写第二套转换逻辑。
        const list: SnapshotAcc[] = msg.accounts || [];
        list.forEach((s) => { seqs[s.id] = s.last_seq ?? 0; });
        accounts = list.map((s) => mergeAccount(s));
        if (syncedCount === 0 && msg.events) {
          const n = Object.values(msg.events).reduce((k: number, arr: any) => k + (arr?.length || 0), 0);
          if (n > 0) syncedCount = n as number;
        }
      } else if (msg.type === 'event') applyEvent(msg.event);
      else if (msg.type === 'ping') ws?.send(JSON.stringify({ type: 'pong' }));
    };
    ws.onclose = (e) => {
      conn = 'offline';
      attempts += 1;
      lastError = `WebSocket 已断开${e?.code ? `（code ${e.code}${e.reason ? ', ' + e.reason : ''}）` : ''}`;
      scheduleReconnect();
    };
    ws.onerror = () => {
      lastError = 'WebSocket 连接/握手失败（检查代理是否转发 /api）';
      try { ws?.close(); } catch {}
    };
  }

  function scheduleReconnect() {
    if (reconnectTimer) clearTimeout(reconnectTimer);
    conn = 'offline';
    reconnectTimer = setTimeout(connect, retryMs);
    nextRetryMs = retryMs;
    retryMs = Math.min(retryMs * 1.5, 10000);
  }

  function resync() {
    if (ws && ws.readyState === WebSocket.OPEN) ws.send(JSON.stringify({ type: 'resync', since: seqs }));
  }

  async function hydrate() {
    try {
      // 能力探测：WS 快照里也有，这里先拿一次，避免首屏按钮闪现
      try {
        const e = await fetch(`${API}/api/env?refresh=1`);
        if (e.ok) {
          const d = await e.json();
          capabilities = d.capabilities || [];
          envChecks = d.checks || {};
        }
      } catch { /* 忽略，WS 会给 */ }
      const r = await fetch(`${API}/api/accounts`);
      if (!r.ok) throw new Error('bad status');
      const list = await r.json();
      loaded = true;
      // 服务端返回空列表也照实显示为空，不回落 mock
      if (Array.isArray(list) && list.length === 0) {
        accounts = [];
        return;
      }
      // 用服务端返回的列表**重建** accounts。
      // 之前用 patchAcc 逐条打补丁，但它只改已有项、不会新增——
      // 移除 mock 预填后列表为空，补丁全部落空，界面显示 0 个账号。
      accounts = list.map((s: any) => mergeAccount(s));
    } catch {
      // 连不上服务端：保持空列表。
      // 不再有"演示数据"兜底 —— 假账号会让人以为引擎真的在跑，
      // 空列表 + 明确的离线横幅才是诚实的。
    }
  }

  function start() { hydrate(); connect(); }
  function stop() { if (reconnectTimer) clearTimeout(reconnectTimer); try { ws?.close(); } catch {} ws = null; }

  return {
    get accounts() { return accounts; },
    get repairEvents() { return repairEvents; },
    get loaded() { return loaded; },
    get conn() { return conn; },
    get serverTime() { return serverTime; },
    get syncedCount() { return syncedCount; },
    get lastError() { return lastError; },
    get attempts() { return attempts; },
    get nextRetryMs() { return nextRetryMs; },
    get connectedAt() { return connectedAt; },
    get apiBase() { return HTTP_BASE; },
    get logLines() { return logLines; },
    get rawEvents() { return rawEvents; },
    get actionResults() { return actionResults; },
    get errorEvents() { return errorEvents; },
    get aiDecisions() { return aiDecisions; },
    get capabilities() { return capabilities; },
    get envChecks() { return envChecks; },
    /** 能从事件流写东西（连接正常） */
    get writable() { return conn !== 'offline'; },
    /** 能起停引擎进程（需要宿主能跑 OAS） */
    get canControl() { return conn !== 'offline' && capabilities.includes('process'); },
    /** 能改配置 */
    get canWriteConfig() { return conn !== 'offline' && capabilities.includes('config_write'); },
    /** 能看截图 */
    get canScreenshot() { return capabilities.includes('screenshot'); },
    /** 能新建账号 */
    get canCreateAccount() { return conn !== 'offline' && capabilities.includes('accounts_create'); },
    /** 热加载是否可用（影响"需重启"提示） */
    get canHotload() { return capabilities.includes('config_hotload'); },
    setAccounts(next: Account[]) { accounts = next; },
    patchAcc, start, stop, connect,
  };
}
