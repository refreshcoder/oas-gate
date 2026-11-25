import { ACCOUNTS } from "./mock";
import type { Account, State } from './types';

const API = import.meta.env.VITE_API || (typeof location !== 'undefined' ? `${location.protocol}//${location.hostname}:8765` : 'http://localhost:8765');

export type Conn = 'connecting' | 'online' | 'offline';

interface SnapshotAcc { id: string; name: string; state: State; last_seq: number }

export function createStream() {
  let accounts = $state<Account[]>([...ACCOUNTS]);
  let conn = $state<Conn>('connecting');
  let serverTime = $state<string>('');
  let syncedCount = $state(0);
  let logLines = $state<{ acc: string; t: string; lv: string; text: string; task: string }[]>([]);
  let capabilities = $state<string[]>(['actions', 'config_write', 'screenshot']);

  let ws: WebSocket | null = null;
  let reconnectTimer: any = null;
  let retryMs = 2000;
  const seqs: Record<string, number> = {};

  function patchAcc(id: string, fn: (a: Account) => Account) {
    accounts = accounts.map(a => (a.id === id ? fn({ ...a }) : a));
  }

  function applyEvent(evt: any) {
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
        patchAcc(acc, a => ({ ...a, current: { ...a.current, task: d.task, progress: 0, startedAt: 0 } }));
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
      case 'log':
        logLines = [{ acc, t: clock, lv: d.level || 'info', text: d.text, task: '' }, ...logLines].slice(0, 500);
        break;
    }
  }

  function connect() {
    if (typeof WebSocket === 'undefined') { conn = 'offline'; return; }
    try {
      ws = new WebSocket(API.replace(/^http/, 'ws') + '/api/stream');
    } catch { scheduleReconnect(); return; }
    ws.onopen = () => {
      conn = 'online'; retryMs = 2000;
      ws?.send(JSON.stringify({ type: 'hello', v: 1, client: '0.1.0' }));
    };
    ws.onmessage = (e) => {
      let msg: any;
      try { msg = JSON.parse(e.data); } catch { return; }
      if (msg.type === 'snapshot') {
        serverTime = msg.server_time;
        capabilities = msg.capabilities || capabilities;
        (msg.accounts || []).forEach((s: SnapshotAcc) => {
          seqs[s.id] = s.last_seq ?? 0;
          patchAcc(s.id, a => ({ ...a, state: s.state || a.state }));
        });
        if (syncedCount === 0 && msg.events) {
          const n = Object.values(msg.events).reduce((k: number, arr: any) => k + (arr?.length || 0), 0);
          if (n > 0) syncedCount = n as number;
        }
      } else if (msg.type === 'event') applyEvent(msg.event);
      else if (msg.type === 'ping') ws?.send(JSON.stringify({ type: 'pong' }));
    };
    ws.onclose = () => { conn = 'offline'; scheduleReconnect(); };
    ws.onerror = () => { try { ws?.close(); } catch {} };
  }

  function scheduleReconnect() {
    if (reconnectTimer) clearTimeout(reconnectTimer);
    conn = 'offline';
    reconnectTimer = setTimeout(connect, retryMs);
    retryMs = Math.min(retryMs * 1.5, 10000);
  }

  function resync() {
    if (ws && ws.readyState === WebSocket.OPEN) ws.send(JSON.stringify({ type: 'resync', since: seqs }));
  }

  async function hydrate() {
    try {
      const r = await fetch(`${API}/api/accounts`);
      if (!r.ok) throw new Error('bad status');
      const list = await r.json();
      for (const s of list) {
        seqs[s.id] = s.last_seq ?? seqs[s.id] ?? 0;
        patchAcc(s.id, a => ({
          ...a,
          state: s.state || a.state,
          current: s.current ? { ...a.current, ...s.current } : a.current,
          stats: s.stats || a.stats,
        }));
      }
    } catch { /* keep mock, WS will retry */ }
  }

  function start() { hydrate(); connect(); }
  function stop() { if (reconnectTimer) clearTimeout(reconnectTimer); try { ws?.close(); } catch {} ws = null; }

  return {
    get accounts() { return accounts; },
    get conn() { return conn; },
    get serverTime() { return serverTime; },
    get syncedCount() { return syncedCount; },
    get logLines() { return logLines; },
    get capabilities() { return capabilities; },
    get writable() { return capabilities.includes('config_write') && conn !== 'offline'; },
    setAccounts(next: Account[]) { accounts = next; },
    patchAcc, start, stop, connect,
  };
}
