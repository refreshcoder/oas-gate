<script lang="ts">
  import { API_BASE } from '../lib/commands';
  import { CheckCircle2, ClipboardList, Clock3, Coins, Gift, ListChecks, Map, Search, Settings2, Sparkles, Sprout, Swords, TrendingUp, XCircle } from '@lucide/svelte';

  let { aid, onadvanced = (_task: string) => {} }: { aid: string; onadvanced?: (task: string) => void } = $props();
  let tasks = $state<any[]>([]);
  let err = $state('');
  let busy = $state('');
  let times = $state<Record<string, string>>({});

  const ICONS: Record<string, any> = {
    'list-checks': ListChecks, search: Search, sprout: Sprout, 'clipboard-list': ClipboardList,
    swords: Swords, sparkles: Sparkles, coins: Coins, 'trending-up': TrendingUp,
    gift: Gift, map: Map,
  };

  function clockOf(s: string) {
    const m = /(\d{2}):(\d{2})/.exec(s || '');
    return m ? `${m[1]}:${m[2]}` : '';
  }

  function nextRunFor(hhmm: string) {
    if (!hhmm) return '';
    const [h, m] = hhmm.split(':').map(Number);
    const d = new Date();
    d.setHours(h, m, 0, 0);
    if (d.getTime() <= Date.now()) d.setDate(d.getDate() + 1);
    const pad = (n: number) => String(n).padStart(2, '0');
    return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}:00`;
  }

  async function load() {
    err = '';
    try {
      const r = await fetch(`${API_BASE}/api/accounts/${encodeURIComponent(aid)}/tasks`);
      const d = await r.json();
      if (!r.ok) throw new Error(d?.detail?.message || `HTTP ${r.status}`);
      tasks = d.tasks || [];
      times = Object.fromEntries(tasks.map((t: any) => [t.id, clockOf(t.next_run)]));
    } catch (e: any) { err = String(e?.message ?? e); }
  }

  async function patch(task: any, body: any) {
    busy = task.id; err = '';
    try {
      const r = await fetch(`${API_BASE}/api/accounts/${encodeURIComponent(aid)}/tasks/${task.id}`, {
        method: 'PATCH', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(body),
      });
      const d = await r.json();
      if (!r.ok) throw new Error(d?.detail?.message || `HTTP ${r.status}`);
      tasks = d.tasks || tasks;
      times = Object.fromEntries(tasks.map((t: any) => [t.id, clockOf(t.next_run)]));
    } catch (e: any) { err = String(e?.message ?? e); }
    finally { busy = ''; }
  }

  function setTime(task: any, hhmm: string) {
    const nr = nextRunFor(hhmm);
    if (nr) void patch(task, { next_run: nr });
  }

  $effect(() => { void load(); });
</script>

<div class="space-y-3">
  {#if err}<div class="text-[12px] text-[var(--red)] border border-[var(--red)]/40 rounded-md px-3 py-2">{err}</div>{/if}
  <div class="text-[11px] text-[var(--dim2)]">
    常用任务只看开关和下一天执行时间；其他参数走「高级配置」。
  </div>
  <div class="grid grid-cols-1 sm:grid-cols-2 gap-2">
    {#each tasks as t}
      {@const Icon = ICONS[t.icon] ?? ListChecks}
      <div class="rounded-[var(--r)] border border-[var(--line)] bg-[var(--panel)] p-3">
        <div class="flex items-center gap-2">
          <span class="text-[var(--violet)]"><Icon size={16} /></span>
          <span class="font-medium text-[12.5px]">{t.label}</span>
          <span class="text-[10px] text-[var(--dim2)]">{t.category}</span>
          <div class="flex-1"></div>
          <input type="checkbox" checked={t.enabled} disabled={busy === t.id}
            onchange={(e) => patch(t, { enabled: (e.currentTarget as HTMLInputElement).checked })} />
        </div>
        <div class="text-[10.5px] text-[var(--dim2)] mt-1">{t.desc}</div>
        <div class="flex items-center gap-2 mt-2 text-[10.5px]">
          <Clock3 size={12} class="text-[var(--dim2)]" />
          <input type="time" value={times[t.id] ?? ''} disabled={busy === t.id}
            onchange={(e) => setTime(t, (e.currentTarget as HTMLInputElement).value)}
            class="bg-[var(--panel2)] border border-[var(--line)] rounded px-1.5 py-0.5" />
          <span class="text-[var(--dim2)]">每天</span>
          {#if t.last_result === 'ok'}<span class="text-[var(--green)] inline-flex items-center gap-1"><CheckCircle2 size={11}/> 成功</span>
          {:else if t.last_result === 'fail'}<span class="text-[var(--red)] inline-flex items-center gap-1"><XCircle size={11}/> 失败</span>
          {:else}<span class="text-[var(--dim2)]">未运行</span>{/if}
          <div class="flex-1"></div>
          <button class="text-[var(--dim)] hover:text-[var(--text)]" title="高级配置" onclick={() => onadvanced(t.id)}>
            <Settings2 size={13} />
          </button>
        </div>
      </div>
    {/each}
  </div>
</div>
