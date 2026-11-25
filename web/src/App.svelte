<script lang="ts">
  import { ACCOUNTS, CONFIG_GROUPS, EMUS } from './lib/mock';
  import { STATE_TEXT } from './lib/types';
  import type { Account } from './lib/types';
  import { createStream } from './lib/events.svelte';
  import { commands } from './lib/commands';
  import { windowFor, classify, pct, toMin, fmt, statusText, statusClass } from './lib/timeline';
  import { layoutTicks, axisTicks, stepFor } from './lib/timeline.points';
  import { onMount } from 'svelte';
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

  /** 时间轴标记点的颜色（只承载语义，旁边必有文字） */
  function dotClass(st: string): string {
    if (st === 'ok') return 'bg-[var(--green)]';
    if (st === 'fail') return 'bg-[var(--red)]';
    if (st === 'running') return 'bg-[var(--blue)]';
    if (st === 'queued' || st === 'waiting') return 'bg-[var(--amber)]';
    return 'bg-[var(--dim2)]';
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

  onMount(() => {
    stream.start();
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

  const tabs = ['overview','timeline','logs','config','history'] as const;
</script>

<div class="h-full flex flex-col" style="height:100vh">
  {#if stream.conn === 'offline'}
    <div class="px-4 py-1.5 text-[12.5px] bg-[#2a2210] border-b border-[#4a3a1c] text-[var(--amber)] flex items-center gap-2">
      与引擎断开 · 每 {2}s 重试 · 当前显示本地快照
      <button class="ml-2 px-2 py-0.5 rounded border border-[#4a3a1c]" onclick={() => stream.connect()}>立即重试</button>
    </div>
  {:else if stream.conn === 'online' && stream.syncedCount > 0}
    <div class="px-4 py-1.5 text-[12.5px] bg-[#0f2a1c] border-b border-[#1f5a3a] text-[var(--green)]">已连接引擎 · 已同步 {stream.syncedCount} 条遗漏事件</div>
  {/if}
  {#if toast}
    <div class="fixed bottom-6 left-1/2 -translate-x-1/2 z-50 px-4 py-2 rounded-lg bg-[var(--panel2)] border border-[var(--line2)] text-[13px] shadow-lg">{toast}</div>
  {/if}
  <!-- top bar -->
  <header class="flex items-center gap-3 px-4 h-[52px] border-b border-[var(--line)] bg-[rgba(14,17,22,.85)] backdrop-blur">
    <button class="flex items-center gap-2 font-bold tracking-wide shrink-0 whitespace-nowrap" onclick={() => go('#/wall')}>
      <span class="w-[9px] h-[9px] rounded-full bg-[var(--green)] shadow-[0_0_0_4px_rgba(61,220,132,.12)]"></span>
      OAS Cockpit <small class="text-[var(--dim2)] font-medium text-[11px]">v2</small>
    </button>
    <div class="flex gap-1.5 shrink-0">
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
    <span class="text-[11.5px] text-[var(--amber)] border border-[#4a3a1c] bg-[#241d10] px-2 py-1 rounded-md whitespace-nowrap shrink-0">引擎 v1.2.3 · 有新提交</span>
    <span class="text-[11.5px] px-2 py-0.5 rounded-md border whitespace-nowrap shrink-0 {stream.conn==='online'?'border-[#1f5a3a] text-[var(--green)]':stream.conn==='connecting'?'border-[var(--line2)] text-[var(--dim2)]':'border-[#4a3a1c] text-[var(--amber)]'}">{stream.conn==='online'?'事件流已连接':stream.conn==='connecting'?'连接引擎中…':'离线快照'}</span>
    <span class="text-[12.5px] font-mono text-[var(--dim2)] min-w-[64px] text-right">{new Date().toLocaleTimeString('zh-CN',{hour12:false})}</span>
  </header>

  <div class="flex flex-1 min-h-0">
    <!-- rail -->
    {#if r.name === 'account'}
    <aside class="w-[220px] border-r border-[var(--line)] flex flex-col bg-[var(--panel)]/40">
      <div class="flex items-center justify-between px-3 py-2 text-[12px] text-[var(--dim2)] border-b border-[var(--line)]">
        <span>账号</span>
        <button class="text-[11px] px-2 py-0.5 rounded border border-[var(--line)]" onclick={() => go('#/wall')}>全部</button>
      </div>
      <div class="flex-1 overflow-y-auto p-2 space-y-1">
        {#each accounts as a}
          <button class="w-full text-left px-2 py-1.5 rounded-lg hover:bg-[var(--panel2)] {a.id === r.id ? 'bg-[var(--panel2)]' : ''}" onclick={() => go('#/a/'+a.id+'/overview')}>
            <div class="flex items-center gap-2 text-[13px]">
              <span class="w-2 h-2 rounded-full {a.state==='RUNNING'?'bg-[var(--green)]':a.state==='NEEDS_HUMAN'?'bg-[var(--red)]':a.state==='QUEUED'?'bg-[var(--amber)]':'bg-[var(--dim2)]'}"></span>
              <span class="font-medium">{a.name}</span>
            </div>
            <div class="text-[11px] text-[var(--dim2)] ml-4 truncate">{STATE_TEXT[a.state]}</div>
          </button>
        {/each}
      </div>
    </aside>
    {/if}

    <main class="flex-1 overflow-y-auto p-5 min-w-0">
      {#if r.name === 'wall'}
        <div class="mb-4 flex items-center justify-between">
          <h1 class="text-[19px] font-semibold">全部账号 ({filtered.length})</h1>
          <div class="flex gap-2">
            <button class="text-[12.5px] px-3 py-1.5 rounded-lg border border-[var(--line)] bg-[var(--panel)]" disabled={!stream.writable} onclick={startAll}>{Object.values(pending).some(p => p.includes('启动')) ? '启动中…' : '全部开始'}</button>
            <button class="text-[12.5px] px-3 py-1.5 rounded-lg border border-[var(--line)] bg-[var(--panel)]" disabled={!stream.writable} onclick={pauseAll}>{Object.values(pending).some(p => p.includes('停止')) ? '停止中…' : '全部暂停'}</button>
            <div class="flex gap-1 ml-2">
              {#each (['all','run','need'] as const) as f}
                <button class="text-[12px] px-2.5 py-1 rounded-md border border-[var(--line)] {filter===f?'bg-[var(--panel2)] text-[var(--text)]':'text-[var(--dim)]'}" onclick={() => filter=f}>
                  {f==='all'?'全部':f==='run'?'运行中':'需处理'}
                </button>
              {/each}
            </div>
          </div>
        </div>
        <div class="grid gap-4" style="grid-template-columns: repeat(auto-fill, minmax(280px, 1fr))">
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
              {#if a.state === 'NEEDS_HUMAN' && a.issue}
                <div class="mt-1 p-2 rounded-lg border border-[var(--red)]/40 bg-[rgba(248,113,113,.06)] text-[12px]">
                  <div class="font-medium text-[var(--red)]">{a.issue.title}</div>
                  <div class="text-[var(--dim)]">{a.issue.desc}</div>
                  <div class="mt-1.5 flex gap-1.5">
                    <button class="text-[11.5px] px-2 py-0.5 rounded bg-[var(--green)] text-[#0b2a1a] font-medium" disabled={!stream.writable || !!isPending(acc?.id ?? '')} onclick={reconnectAccount}>{isPending(acc?.id ?? '') === '重连…' ? '重连中…' : '重连模拟器'}</button>
                    <button class="text-[11.5px] px-2 py-0.5 rounded bg-[var(--panel2)] border border-[var(--line)]">跳过该实例</button>
                    <button class="text-[11.5px] px-2 py-0.5 rounded bg-[var(--panel2)] border border-[var(--line)]">看日志与截图</button>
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
            <button class="text-[12.5px] px-3 py-1.5 rounded-lg bg-[var(--panel2)] border border-[var(--line)] disabled:opacity-50"
              disabled={!stream.writable || !!isPending(acc.id)} onclick={toggleAccount}>
              {isPending(acc.id) ?? (acc?.state === 'RUNNING' || acc?.state === 'PREPARING' || acc?.state === 'QUEUED' ? '暂停' : '开始')}
            </button>
          </div>
          <div class="text-[12px] text-[var(--dim2)]">{acc.emu} · 已运行 2h14m · 今日完成 {acc.stats.done} 项</div>
        </div>

        <nav class="flex gap-1 mb-4 border-b border-[var(--line)]">
          {#each tabs as t}
            <button class="px-3 py-2 text-[13px] border-b-2 {r.tab===t?'border-[var(--blue)] text-[var(--text)]':'border-transparent text-[var(--dim)]'}" onclick={() => go('#/a/'+acc.id+'/'+t)}>
              {t==='overview'?'概览':t==='timeline'?'时间轴':t==='logs'?'日志':t==='config'?'配置':'历史'}
            </button>
          {/each}
        </nav>

        {#if r.tab === 'overview'}
          <div class="grid gap-4" style="grid-template-columns: 1fr 320px">
            <div class="space-y-4">
              <div class="rounded-[var(--r)] border border-[var(--line)] bg-[var(--panel)] p-5">
                <div class="text-[12px] text-[var(--dim2)] mb-1">现在在做什么</div>
                <div class="text-[26px] font-semibold leading-tight">{acc.current.task}</div>
                <div class="text-[13px] text-[var(--dim)] mt-1">{acc.current.step}</div>
                <div class="mt-3 h-2 rounded bg-[var(--panel2)] overflow-hidden">
                  <div class="h-full bg-[var(--blue)] transition-all" style="width:{Math.round(acc.current.progress*100)}%"></div>
                </div>
                <div class="mt-1 text-[11px] font-mono text-[var(--dim2)]">{Math.round(acc.current.progress*100)}%</div>
              </div>
              {#if acc.state === 'NEEDS_HUMAN' && acc.issue}
                <div class="rounded-[var(--r)] border border-[var(--red)] bg-[rgba(248,113,113,.06)] p-4">
                  <div class="font-semibold text-[var(--red)] mb-1">! {acc.issue.title}</div>
                  <div class="text-[13px] text-[var(--dim)] mb-3">{acc.issue.desc}</div>
                  <div class="flex gap-2">
                    <button class="text-[12px] px-3 py-1.5 rounded-md bg-[var(--green)] text-[#0b2a1a] font-medium" disabled={!stream.writable || !!isPending(acc?.id ?? '')} onclick={reconnectAccount}>{isPending(acc?.id ?? '') === '重连…' ? '重连中…' : '重连模拟器'}</button>
                    <button class="text-[12px] px-3 py-1.5 rounded-md bg-[var(--panel2)] border border-[var(--line)]" disabled={!stream.writable || !!isPending(acc?.id ?? '')} onclick={skipAccount}>{isPending(acc?.id ?? '') === '跳过…' ? '跳过中…' : '跳过该实例'}</button>
                    <button class="text-[12px] px-3 py-1.5 rounded-md bg-[var(--panel2)] border border-[var(--line)]" onclick={() => go('#/a/'+acc.id+'/logs')}>看日志与截图</button>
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
                {#each acc.health as h}
                  <div class="flex items-center justify-between text-[12.5px] py-1 border-b border-[var(--line)] last:border-0">
                    <span class="text-[var(--dim)]">{h[0]}</span>
                    <span class="font-mono {h[2]==='ok'?'text-[var(--green)]':'text-[var(--amber)]'}">{h[1]}</span>
                  </div>
                {/each}
              </div>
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
          {@const g = classify(acc.schedule as any, win)}
          {@const lay = layoutTicks(g.inWindow as any, win)}
          {@const step = stepFor(win)}
          {@const axis = axisTicks(win, step)}
          <div class="rounded-[var(--r)] border border-[var(--line)] bg-[var(--panel)] p-4">
            <div class="flex items-center gap-2 mb-3 flex-wrap">
              <div class="text-[13px] font-medium">今天 · {fmt(win[0])} – {fmt(win[1])}</div>
              {#if g.pastEarly.length}
                <button class="text-[11px] px-1.5 py-0.5 rounded bg-[var(--panel2)] text-[var(--dim)] hover:text-[var(--text)]"
                  onclick={() => scrollToGroup('grp-early')}>→ 今日凌晨 {g.pastEarly.length} 项</button>
              {/if}
              {#if g.future.length}
                <button class="text-[11px] px-1.5 py-0.5 rounded bg-[var(--panel2)] text-[var(--dim)] hover:text-[var(--text)]"
                  onclick={() => scrollToGroup('grp-future')}>→ 之后 {g.future.reduce((n, x) => n + x.blocks.length, 0)} 项</button>
              {/if}
              <div class="flex-1"></div>
              <div class="flex gap-1">
                {#each [6, 12, 18] as sp}
                  <button class="text-[11.5px] px-2 py-0.5 rounded border border-[var(--line)] {tlSpan === sp ? 'bg-[var(--panel2)] text-[var(--text)]' : 'text-[var(--dim)]'}"
                    onclick={() => tlSpan = sp}>{sp}h</button>
                {/each}
              </div>
            </div>

            <div class="relative bg-[var(--panel2)] rounded px-1 py-1 overflow-hidden"
              style="height:{(28 + lay.lanes * 20)}px">
              <!-- 时刻网格 -->
              {#each axis as t}
                <div class="absolute top-0 bottom-4 w-px bg-[var(--line)]/60" style="left:{t.x}%"></div>
                <div class="absolute bottom-0 text-[9.5px] font-mono text-[var(--dim2)]"
                  style="left:{t.x}%;{t.x < 3 ? '' : t.x > 97 ? 'transform:translateX(-100%)' : 'transform:translateX(-50%)'}">{fmt(t.min)}</div>
              {/each}

              <!-- 当前时刻线 -->
              <div class="absolute top-0 bottom-4 w-px bg-[var(--red)]" style="left:{pct(nowMin(), win)}%"></div>

              <!-- 时刻标记：不做宽度，只标位置 -->
              {#each lay.ticks as tk}
                <div class="absolute flex items-center gap-1 whitespace-nowrap text-[10.5px] leading-none"
                  style="left:{tk.x}%;top:{(4 + tk.lane * 20)}px;{tk.flip ? 'transform:translateX(-100%)' : ''}"
                  title="{tk.block.task} · {tk.block.s} · {statusText(tk.block.st)}">
                  <span class="w-1.5 h-1.5 rounded-full shrink-0 {dotClass(tk.block.st)}"></span>
                  <span class="font-mono text-[var(--dim2)]">{tk.block.s}</span>
                  <span class="text-[var(--dim)] max-w-[150px] truncate">{tk.block.task}</span>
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
              点击任一行可在日志中定位该任务 · 窗口外的任务见下方明细
            </div>
          </div>

          <div class="mt-3 rounded-[var(--r)] border border-[var(--line)] bg-[var(--panel)] p-4">
            <div class="flex items-baseline gap-2 mb-2">
              <div class="text-[13px] font-medium">计划明细</div>
              <div class="text-[11px] text-[var(--dim2)]">时刻为引擎上报的计划开始时间；引擎不提供时长，故不显示区间</div>
            </div>

            {#if g.undetermined.length}
              <div class="mb-3">
                <div class="text-[11.5px] text-[var(--amber)] mb-1">未定（排队 / 等待调度）</div>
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
            <div class="flex items-center gap-2 mb-3">
              <input class="flex-1 text-[12.5px] px-3 py-1.5 rounded-lg bg-[var(--panel2)] border border-[var(--line)] outline-none focus:border-[var(--blue)]" placeholder="搜索日志…" bind:value={logQ} />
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
            <div class="font-mono text-[12px] space-y-0.5 max-h-[60vh] overflow-y-auto">
              {#each acc.logs.filter(l => (logLv==='ALL'||l.lv.toUpperCase()===logLv) && (!logQ || l.text.includes(logQ) || l.task.includes(logQ))) as l}
                <div class="flex gap-2 py-0.5 px-1 rounded hover:bg-[var(--panel2)]">
                  <span class="text-[var(--dim2)] w-16 shrink-0">{l.t}</span>
                  <span class="w-12 shrink-0 {l.lv==='error'?'text-[var(--red)]':l.lv==='warn'?'text-[var(--amber)]':l.lv==='debug'?'text-[var(--dim2)]':'text-[var(--green)]'}">{l.lv}</span>
                  <span class="text-[var(--blue)] w-28 shrink-0 truncate">{l.task}</span>
                  <span class="flex-1 break-all">{l.text}{#if l.rep && l.rep>1}<span class="text-[var(--dim2)]"> ×{l.rep}</span>{/if}</span>
                </div>
              {/each}
            </div>
          </div>
        {:else if r.tab === 'config'}
          <div class="rounded-[var(--r)] border border-[var(--line)] bg-[var(--panel)] p-4 space-y-3">
            {#each CONFIG_GROUPS as g}
            <details open={g.open} class='mb-2'>
              <summary class='text-[13px] font-medium cursor-pointer py-1'>{g.name} ({g.items.length})</summary>
              <div class='space-y-2 pt-2'>
                {#each g.items as it}
                  <div class='flex items-center gap-2 text-[12.5px]'>
                    <span class='w-32 text-[var(--dim)]'>{it.label}</span>
                    {#if it.type==='switch'}
                      <span class='font-mono'>{it.value?'开':'关'}</span>
                    {:else}
                      <span class='font-mono'>{it.value}{it.unit?' '+it.unit:''}</span>
                    {/if}
                    {#if it.restart}<span class='text-[10px] px-1 py-0.5 rounded bg-[var(--amber)]/20 text-[var(--amber)]'>需重启</span>{/if}
                  </div>
                {/each}
              </div>
            </details>
          {/each}
            <p class="text-[12px] text-[var(--dim2)]">配置页（schema 驱动表单）— 见 prototype 深链 #/a/datengu/config。M0 仅占位，M2 实现。</p>
          </div>
        {:else if r.tab === 'history'}
          <div class="rounded-[var(--r)] border border-[var(--line)] bg-[var(--panel)] p-4">
            <div class="text-[13px] font-medium mb-3">运行记录</div>
            <div class="space-y-1">
              {#each acc.history as h}
                <div class="flex items-center gap-3 text-[12.5px] py-1.5 border-b border-[var(--line)] last:border-0">
                  <span class="text-[var(--dim2)] w-12">{h.d}</span>
                  <span class="flex-1">{h.task}</span>
                  <span class="font-mono text-[var(--dim2)]">{h.dur}</span>
                  <span class="text-[11px] px-1.5 py-0.5 rounded {h.r==='ok'?'bg-[var(--green)]/20 text-[var(--green)]':h.r==='bad'?'bg-[var(--red)]/20 text-[var(--red)]':'bg-[var(--panel2)] text-[var(--dim2)]'}">{h.r}</span>
                  {#if h.why}<span class="text-[11px] text-[var(--dim2)]">· {h.why}</span>{/if}
                </div>
              {/each}
            </div>
          </div>
        {/if}
      {:else if r.name === 'wizard'}
        <div class="max-w-[900px] mx-auto mt-8 rounded-[var(--r)] border border-[var(--line)] bg-[var(--panel)] p-8">
          <h1 class="text-[19px] font-semibold mb-2">首次运行向导</h1>
          <p class="text-[13px] text-[var(--dim)] mb-6">① 选模拟器 ── ② 起个名 ── ③ 选方案 ──▶ 开始</p>
          <div class="grid gap-3" style="grid-template-columns: repeat(3, 1fr)">
            {#each EMUS as e}
            <div class='rounded-lg border border-[var(--line)] bg-[var(--panel2)] p-4 text-center'>
              <div class='font-medium'>{e.name}</div>
              <div class='text-[11px] text-[var(--dim2)] mt-1'>{e.dd}</div>
            </div>
          {/each}
          </div>
          <p class="text-[12px] text-[var(--dim2)] mt-6">向导完整流程见 prototype 深链 #/wizard。M0 仅占位。</p>
          <button class="mt-4 text-[12.5px] px-3 py-1.5 rounded-lg bg-[var(--panel2)] border border-[var(--line)]" onclick={() => go('#/wall')}>跳过，去账号墙</button>
        </div>
      {/if}
    </main>
  </div>
</div>
EOF
echo done