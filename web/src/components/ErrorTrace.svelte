<script lang="ts">
  import { API_BASE } from '../lib/commands';
  import { AlertTriangle, Camera, ChevronDown, Clock3, LoaderCircle, Wrench } from '@lucide/svelte';

  let { aid = '', scope = 'account', onscreenshot = (_span: string | null) => {} }: {
    aid?: string;
    scope?: 'account' | 'global';
    onscreenshot?: (span: string | null) => void;
  } = $props();

  let items = $state<any[]>([]);
  let detail = $state<Record<string, any>>({});
  let open = $state<string | null>(null);
  let loading = $state(false);
  let err = $state('');
  let accountState = $state('');

  const SOURCE: Record<string, string> = {
    global: 'OAS 全局', prefix: '前缀归属', text: '日志文本归属', process: '进程名', argv: '启动参数（低置信）',
    legacy: '历史归属（低置信）', unknown: '来源未知',
  };

  const STATUS: Record<string, string> = {
    open: '仅记录错误', recovered: '已恢复', detected: '已检测', repairing: '自动修复中', verifying: '观察中',
    fixed: '已修复', failed: '修复失败', ai_deciding: 'AI 判定中', ai_repairing: 'AI 修复中',
    ai_verifying: 'AI 观察中', ai_fixed: 'AI 已修复', ai_failed: 'AI 失败',
    ai_skipped: 'AI 跳过', ai_done: 'AI 已执行', ai_report: 'AI 仅报告',
  };

  async function load() {
    loading = true; err = '';
    try {
      const base = scope === 'global'
        ? `${API_BASE}/api/oas/errors`
        : `${API_BASE}/api/accounts/${encodeURIComponent(aid)}/errors`;
      const r = await fetch(`${base}?limit=100`);
      const d = await r.json();
      if (!r.ok) throw new Error(d?.detail?.message || `HTTP ${r.status}`);
      items = d.items || [];
      accountState = d.account_state || '';
    } catch (e: any) { err = String(e?.message ?? e); }
    finally { loading = false; }
  }

  async function toggle(key: string) {
    if (open === key) { open = null; return; }
    open = key;
    if (detail[key]) return;
    try {
      const base = scope === 'global'
        ? `${API_BASE}/api/oas/errors`
        : `${API_BASE}/api/accounts/${encodeURIComponent(aid)}/errors`;
      const r = await fetch(`${base}?key=${encodeURIComponent(key)}`);
      const d = await r.json();
      if (r.ok) detail = { ...detail, [key]: d };
    } catch { /* keep list usable */ }
  }

  function when(s: string) {
    if (!s) return '—';
    const d = new Date(s);
    return isNaN(d.getTime()) ? s : d.toLocaleString('zh-CN', { hour12: false });
  }

  $effect(() => { void load(); });
</script>

<div class="space-y-2">
  <div class="flex items-center gap-2">
    <span class="text-[11px] text-[var(--dim2)]">{scope === 'global' ? 'OAS 父进程/全局错误；不会归到任何配置。' : '每次错误、自动修复、AI 判定与最终结果都在这里，gateway 重启也不会丢。'}{accountState ? ` 当前账号：${accountState}` : ''}</span>
    <div class="flex-1"></div>
    <button class="text-[11px] text-[var(--dim)] hover:text-[var(--text)]" onclick={load}>刷新</button>
  </div>
  {#if err}<div class="text-[12px] text-[var(--red)]">{err}</div>{/if}
  {#if loading && !items.length}
    <div class="text-[12px] text-[var(--dim2)] flex items-center gap-2"><LoaderCircle size={13} class="animate-spin" />读取中…</div>
  {:else if !items.length}
    <div class="rounded-[var(--r)] border border-dashed border-[var(--line2)] p-6 text-center text-[12px] text-[var(--dim2)]">
      没有错误记录。
    </div>
  {/if}

  {#each items as it (it.key)}
    <div class="rounded-[var(--r)] border border-[var(--line)] bg-[var(--panel)]">
      <button class="w-full text-left px-3 py-2.5" onclick={() => toggle(it.key)}>
        <div class="flex items-center gap-2 min-w-0">
          <AlertTriangle size={14} class={it.status === 'fixed' || it.status === 'ai_fixed' || it.status === 'recovered' ? 'text-[var(--green)]' : it.active ? 'text-[var(--amber)]' : 'text-[var(--red)]'} />
          <span class="text-[12.5px] font-medium truncate">{it.title}</span>
          <span class="text-[10.5px] px-1.5 py-0.5 rounded bg-[var(--panel2)] text-[var(--dim)] shrink-0">{STATUS[it.status] || it.status}</span>
          {#if it.repeat > 1}<span class="text-[10.5px] font-mono text-[var(--amber)] shrink-0">×{it.repeat}</span>{/if}
          <div class="flex-1"></div>
          <span class="text-[10.5px] text-[var(--dim2)] font-mono shrink-0">{when(it.last_at)}</span>
          <ChevronDown size={13} class={open === it.key ? 'rotate-180' : ''} />
        </div>
        <div class="text-[10.5px] text-[var(--dim2)] mt-1 truncate">{it.hint}</div>
      </button>

      {#if open === it.key}
        <div class="border-t border-[var(--line)] px-3 py-2.5 space-y-2">
          <div class="flex flex-wrap items-center gap-2 text-[10.5px] text-[var(--dim2)]">
            <span class="inline-flex items-center gap-1"><Clock3 size={11}/>{when(it.first_at)}</span>
            <span class="text-[var(--dim2)]">来源：{SOURCE[it.source] || it.source || '未知'}</span>
            {#if it.channel}<span class="inline-flex items-center gap-1"><Wrench size={11}/>{it.channel}</span>{/if}
            {#if it.ai_action}<span class="text-[var(--violet)]">AI：{it.ai_action}</span>{/if}
            {#if it.has_screenshot && scope !== 'global'}
              <button class="inline-flex items-center gap-1 text-[var(--blue)]" onclick={() => onscreenshot(it.screen_dir)}>
                <Camera size={11}/>看当时截图
              </button>
            {/if}
          </div>
          {#if detail[it.key]?.timeline?.length}
            <div class="space-y-1.5">
              {#each detail[it.key].timeline as ev, i}
                <div class="flex gap-2 text-[11px]">
                  <span class="font-mono text-[10px] text-[var(--dim2)] shrink-0 w-[52px]">{String(ev.at || '').slice(11, 19)}</span>
                  <span class="w-1.5 h-1.5 rounded-full mt-1 shrink-0 {i === detail[it.key].timeline.length - 1 ? 'bg-[var(--amber)]' : 'bg-[var(--dim2)]'}"></span>
                  <div class="min-w-0">
                    <span class="text-[var(--text)]">{ev.label}</span>
                    {#if ev.detail}<span class="text-[var(--dim)] break-words"> · {ev.detail}</span>{/if}
                  </div>
                </div>
              {/each}
            </div>
          {:else}
            <div class="text-[11px] text-[var(--dim2)]">没有更细的处理记录；这条错误发生在旧版本，只有错误事件本身。</div>
          {/if}
        </div>
      {/if}
    </div>
  {/each}
</div>
