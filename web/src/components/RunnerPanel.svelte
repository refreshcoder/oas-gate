<script lang="ts">
  import { onMount } from 'svelte';
  import { API_BASE } from '../lib/commands';

  let { onmessage = (_m: string) => {} }: { onmessage?: (m: string) => void } = $props();
  let status = $state<any>(null);
  let selected = $state<string>('');
  let detail = $state<any>(null);
  let catalog = $state<any[]>([]);
  let busy = $state<string>('');
  let tick = $state(0);
  let timer: any = null;
  let shotFailed = $state(false);
  let error = $state('');

  async function api(path: string, method = 'GET', body?: any) {
    const r = await fetch(`${API_BASE}/api/runner${path}`, {
      method,
      headers: body === undefined ? undefined : { 'Content-Type': 'application/json' },
      body: body === undefined ? undefined : JSON.stringify(body),
    });
    const d = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(d?.detail?.message || d?.detail || `HTTP ${r.status}`);
    return d;
  }

  async function refresh() {
    try {
      status = await api('/status');
      error = '';
      const list = status?.accounts ?? [];
      if (!selected && list.length) selected = list[0].acc;
      if (selected) detail = await api(`/accounts/${encodeURIComponent(selected)}`);
      tick++;
    } catch (e: any) {
      error = String(e?.message ?? e);
    }
  }

  async function act(label: string, fn: () => Promise<any>) {
    busy = label;
    try {
      await fn();
      await refresh();
      onmessage(label + ' 完成');
    } catch (e: any) {
      onmessage(label + ' 失败：' + String(e?.message ?? e));
    } finally {
      busy = '';
    }
  }

  function select(id: string) {
    selected = id;
    shotFailed = false;
    detail = null;
    void refresh();
  }

  function safetyResume(a: any) {
    const reason = window.prompt('请输入确认原因（安全暂停必须人工确认）', '已检查截图和设备');
    if (!reason?.trim()) return;
    act('安全恢复', () => api(`/accounts/${encodeURIComponent(a.acc)}/safety-resume`, 'POST', { reason }));
  }

  async function loadCatalog() {
    try {
      const d = await api('/actions');
      catalog = d.actions ?? [];
    } catch { catalog = []; }
  }

  function requestAction(a: any, actionId: string) {
    act(`提议 ${actionId}`, () => api(`/accounts/${encodeURIComponent(a.acc)}/actions/request`, 'POST', { action_id: actionId }));
  }

  function decide(a: any, approval: any, decision: 'approve' | 'reject') {
    act(decision === 'approve' ? '批准动作' : '拒绝动作', () => api(
      `/accounts/${encodeURIComponent(a.acc)}/approvals/${encodeURIComponent(approval.id)}`,
      'POST',
      { decision, reason: decision === 'approve' ? 'UI 人工确认' : 'UI 拒绝' },
    ));
  }

  onMount(() => {
    void refresh();
    void loadCatalog();
    timer = setInterval(refresh, 2500);
    return () => clearInterval(timer);
  });

  const accounts = $derived(status?.accounts ?? []);
  const acct = $derived(accounts.find((a: any) => a.acc === selected) ?? null);
  const evs = $derived(detail?.events ?? []);
  const actions = $derived(detail?.actions ?? []);
  const approvals = $derived(detail?.approvals ?? []);
  const pendingApprovals = $derived(approvals.filter((x: any) => x.status === 'pending'));
  const availableActions = $derived(acct
    ? catalog.filter((x: any) => x.page === acct.last_page)
    : []);
</script>

<div class="space-y-3">
  {#if error}
    <div class="text-[12px] text-[var(--red)] border border-[var(--red)]/40 rounded-md px-3 py-2">{error}</div>
  {/if}

  {#if status}
    <div class="rounded-[var(--r)] border border-[var(--line)] bg-[var(--panel)] p-4">
      <div class="flex items-center gap-2 flex-wrap">
        <span class="text-[13px] font-medium">Runner 控制面</span>
        <span class="text-[10px] px-1.5 py-0.5 rounded {status.enabled ? 'bg-[var(--green)]/15 text-[var(--green)]' : 'bg-[var(--panel2)] text-[var(--dim2)]'}">{status.enabled ? '已启用' : '未启用'}</span>
        <span class="text-[10px] px-1.5 py-0.5 rounded {status.service_alive ? 'bg-[var(--green)]/15 text-[var(--green)]' : 'bg-[var(--amber)]/15 text-[var(--amber)]'}">{status.service_alive ? 'Runner 进程在线' : 'Runner 进程离线'}</span>
        <span class="text-[10px] px-1.5 py-0.5 rounded bg-[var(--panel2)] text-[var(--dim2)]">动作：{status.actions_enabled ? '已开启' : '禁用'}</span>
        <div class="flex-1"></div>
        <button class="text-[11px] px-2 py-1 rounded border border-[var(--line)] disabled:opacity-40" disabled={!!busy}
          onclick={() => act(status.process_enabled ? '关闭观察进程' : '开启观察进程', () => api('/process', 'POST', { enabled: !status.process_enabled }))}>
          {status.process_enabled ? '关闭观察进程' : '开启观察进程'}
        </button>
        {#if status.emergency_stop}
          <button class="text-[11px] px-2 py-1 rounded border border-[var(--green)]/50 text-[var(--green)] disabled:opacity-40" disabled={!!busy}
            onclick={() => act('解除急停', () => api('/emergency-resume', 'POST', {}))}>解除急停</button>
        {:else}
          <button class="text-[11px] px-2 py-1 rounded border border-[var(--red)]/50 text-[var(--red)] disabled:opacity-40" disabled={!!busy}
            onclick={() => act('急停', () => api('/emergency-stop', 'POST', { reason: 'UI 手动急停' }))}>急停</button>
        {/if}
      </div>
      <div class="text-[11px] text-[var(--dim2)] mt-2">
        {#if status.emergency_stop}
          <span class="text-[var(--red)]">急停中：{status.stop_reason || '无原因'}</span>
        {:else if !status.process_enabled}
          Runner 当前处于关闭状态；即使启用账号也不会截图。
        {:else}
          Runner 进程已开启；Phase 1 只有 observe，不会执行任何游戏动作。
        {/if}
      </div>
    </div>

    <div class="grid grid-cols-1 lg:grid-cols-[240px_minmax(0,1fr)] gap-3">
      <div class="rounded-[var(--r)] border border-[var(--line)] bg-[var(--panel)] p-2">
        <div class="text-[11.5px] text-[var(--dim2)] px-2 py-1">账号</div>
        {#each accounts as a}
          <button class="w-full text-left px-2 py-2 rounded-lg hover:bg-[var(--panel2)] {selected === a.acc ? 'bg-[var(--panel2)]' : ''}"
            onclick={() => select(a.acc)}>
            <div class="flex items-center gap-2">
              <span class="text-[12.5px] font-medium">{a.acc}</span>
              <span class="ml-auto text-[10px] px-1.5 py-0.5 rounded {a.runner_state === 'PAUSED_SAFETY' ? 'bg-[var(--red)]/15 text-[var(--red)]' : a.runner_state === 'OBSERVING' ? 'bg-[var(--green)]/15 text-[var(--green)]' : 'bg-[var(--panel)] text-[var(--dim2)]'}">{a.runner_state}</span>
            </div>
            <div class="text-[10px] text-[var(--dim2)] mt-0.5">{a.enabled ? '已启用' : '未启用'} · {a.mode} · {a.last_page || '未观察'}</div>
          </button>
        {/each}
      </div>

      {#if acct}
        <div class="space-y-3">
          <div class="rounded-[var(--r)] border border-[var(--line)] bg-[var(--panel)] p-4">
            <div class="flex items-center gap-2 flex-wrap">
              <span class="text-[13px] font-medium">{acct.acc}</span>
              <span class="text-[11px] text-[var(--dim2)]">页面 {acct.last_page || '—'}</span>
              <div class="flex-1"></div>
              <button class="text-[11px] px-2 py-1 rounded border border-[var(--line)] disabled:opacity-40" disabled={!!busy}
                onclick={() => act('启用账号', () => api(`/accounts/${encodeURIComponent(acct.acc)}/enable`, 'POST', {}))}>启用</button>
              <button class="text-[11px] px-2 py-1 rounded border border-[var(--line)] disabled:opacity-40" disabled={!!busy}
                onclick={() => act('禁用账号', () => api(`/accounts/${encodeURIComponent(acct.acc)}/disable`, 'POST', {}))}>禁用</button>
              <button class="text-[11px] px-2 py-1 rounded border border-[var(--line)] disabled:opacity-40" disabled={!!busy}
                onclick={() => act('开始观察', () => api(`/accounts/${encodeURIComponent(acct.acc)}/start`, 'POST', { mode: 'observe' }))}>开始观察</button>
              {#if status.actions_enabled}
                <button class="text-[11px] px-2 py-1 rounded border border-[var(--violet)]/50 text-[var(--violet)] disabled:opacity-40" disabled={!!busy}
                  onclick={() => act('开始 assist', () => api(`/accounts/${encodeURIComponent(acct.acc)}/start`, 'POST', { mode: 'assist' }))}>开始 assist</button>
              {/if}
              <button class="text-[11px] px-2 py-1 rounded border border-[var(--line)] disabled:opacity-40" disabled={!!busy}
                onclick={() => act('暂停', () => api(`/accounts/${encodeURIComponent(acct.acc)}/pause`, 'POST', { reason: 'UI 手动暂停' }))}>暂停</button>
              <button class="text-[11px] px-2 py-1 rounded border border-[var(--line)] disabled:opacity-40" disabled={!!busy}
                onclick={() => act('恢复', () => api(`/accounts/${encodeURIComponent(acct.acc)}/resume`, 'POST', {}))}>恢复</button>
              {#if acct.runner_state === 'PAUSED_SAFETY'}
                <button class="text-[11px] px-2 py-1 rounded border border-[var(--amber)]/50 text-[var(--amber)] disabled:opacity-40" disabled={!!busy}
                  onclick={() => safetyResume(acct)}>安全恢复</button>
              {/if}
            </div>
            {#if acct.last_error}
              <div class="text-[11px] text-[var(--amber)] mt-2 break-words">{acct.last_error}</div>
            {/if}
            {#if detail?.usage}
              <div class="text-[10.5px] text-[var(--dim2)] mt-2 flex flex-wrap gap-x-3 gap-y-1">
                <span>今日动作 {detail.usage.day_actions ?? 0}/{status.limits?.daily_actions_max ?? '—'}</span>
                <span>会话动作 {detail.usage.session_actions ?? 0}/{status.limits?.session_actions_max ?? '—'}</span>
                <span>每分钟 {detail.usage.minute_count ?? 0}/{status.limits?.max_actions_per_min ?? '—'}</span>
                <span>活跃 {Math.round(detail.usage.active_seconds ?? 0)}s/{((status.limits?.daily_active_max_minutes ?? 0) * 60)}s</span>
              </div>
            {/if}
            {#if status.actions_enabled}
              <div class="mt-3 pt-3 border-t border-[var(--line)]">
                <div class="text-[11.5px] text-[var(--dim2)] mb-1.5">单步人工动作（每次必须审批）</div>
                {#if acct.mode !== 'assist'}
                  <div class="text-[10.5px] text-[var(--dim2)]">当前为 {acct.mode} 模式；切换到 assist 后才能提议动作。</div>
                {:else if availableActions.length === 0}
                  <div class="text-[10.5px] text-[var(--dim2)]">当前页面 {acct.last_page || '—'} 没有配置动作。</div>
                {:else}
                  <div class="flex gap-1.5 flex-wrap">
                    {#each availableActions as item}
                      <button class="text-[10.5px] px-2 py-1 rounded border border-[var(--violet)]/40 text-[var(--violet)] disabled:opacity-40"
                        disabled={!!busy || pendingApprovals.length > 0}
                        title={item.source}
                        onclick={() => requestAction(acct, item.id)}>{item.id}</button>
                    {/each}
                  </div>
                {/if}
              </div>
            {:else}
              <div class="mt-3 text-[10.5px] text-[var(--dim2)]">动作执行未启用（RUNNER_ACTIONS_ENABLED=0）；仅可观察。</div>
            {/if}
            {#each pendingApprovals as approval}
              <div class="mt-2 rounded-lg border border-[var(--amber)]/40 bg-[var(--amber)]/5 p-2.5">
                <div class="text-[11.5px] text-[var(--amber)]">等待人工审批：{approval.proposal?.action_id}</div>
                <div class="text-[10.5px] text-[var(--dim2)] mt-1 font-mono break-all">
                  page={approval.proposal?.page} point={JSON.stringify(approval.proposal?.point)} score={approval.proposal?.score}
                </div>
                <div class="text-[10.5px] text-[var(--dim2)] mt-1">风险：{approval.risk} · 到期：{String(approval.expires_at || '').slice(0, 19)}</div>
                <div class="flex gap-1.5 mt-2">
                  <button class="text-[10.5px] px-2 py-1 rounded border border-[var(--green)]/50 text-[var(--green)] disabled:opacity-40" disabled={!!busy}
                    onclick={() => decide(acct, approval, 'approve')}>批准并执行</button>
                  <button class="text-[10.5px] px-2 py-1 rounded border border-[var(--red)]/50 text-[var(--red)] disabled:opacity-40" disabled={!!busy}
                    onclick={() => decide(acct, approval, 'reject')}>拒绝</button>
                </div>
              </div>
            {/each}
            {#if acct.last_screenshot}
              <div class="mt-3 rounded-lg border border-[var(--line)] bg-black/20 overflow-hidden">
                {#if !shotFailed}
                  <img src={`${API_BASE}/api/runner/accounts/${encodeURIComponent(acct.acc)}/screenshot?t=${tick}`}
                    alt="最新观察截图" class="w-full max-h-[360px] object-contain"
                    onerror={() => { shotFailed = true; }} />
                {:else}
                  <div class="p-4 text-[11px] text-[var(--dim2)]">截图不可用（可能已过期）</div>
                {/if}
              </div>
            {:else}
              <div class="mt-3 text-[11px] text-[var(--dim2)]">尚无观察截图。开启观察进程并启动 observe 后出现。</div>
            {/if}
          </div>

          <div class="rounded-[var(--r)] border border-[var(--line)] bg-[var(--panel)] p-4">
            <div class="text-[12px] font-medium mb-2">最近事件</div>
            {#if evs.length === 0}
              <div class="text-[11px] text-[var(--dim2)]">没有事件</div>
            {:else}
              <div class="space-y-1 max-h-[240px] overflow-y-auto">
                {#each evs as e}
                  <div class="flex items-start gap-2 text-[10.5px] font-mono">
                    <span class="text-[var(--dim2)] shrink-0">{String(e.ts || '').slice(11, 19)}</span>
                    <span class="text-[var(--violet)] shrink-0">{e.type}</span>
                    <span class="text-[var(--dim)] truncate">{JSON.stringify(e.data)}</span>
                  </div>
                {/each}
              </div>
            {/if}
          </div>

          <div class="rounded-[var(--r)] border border-[var(--line)] bg-[var(--panel)] p-4">
            <div class="text-[12px] font-medium mb-2">动作记录（Phase 1 应为空）</div>
            {#if actions.length === 0}
              <div class="text-[11px] text-[var(--dim2)]">没有动作</div>
            {:else}
              <div class="space-y-1">
                {#each actions as a}
                  <div class="text-[10.5px] font-mono text-[var(--dim)]">{a.ts?.slice(11,19)} {a.kind} {a.target} {a.result}</div>
                {/each}
              </div>
            {/if}
          </div>
        </div>
      {/if}
    </div>
  {/if}
</div>
