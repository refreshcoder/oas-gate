<script lang="ts">
  /**
   * OAS 服务托管：状态 / 启停 / 仓库与分支切换 / 更新 / 日志。
   *
   * 所有请求带 X-OAS-Token（存 localStorage）；token 在 gateway/oas-service.json。
   * 更新只做 fast-forward，分叉会拒绝；重启前要求账号空闲（可强制）。
   */
  import { API_BASE } from '../lib/commands';

  let { onmessage = (_m: string) => {} }: { onmessage?: (m: string) => void } = $props();

  let token = $state('');
  let saved = $state(false);
  let busy = $state('');
  let err = $state('');
  let status = $state<any>(null);
  let branches = $state<string[]>([]);
  let remote = $state('origin');
  let branch = $state('');
  let remoteUrl = $state('');
  let logs = $state<string[]>([]);
  let showLogs = $state(false);
  let restart = $state(true);
  let force = $state(false);

  const KEY = 'oasServiceToken';

  function authHeaders(): Record<string, string> {
    return { 'X-OAS-Token': token, 'Content-Type': 'application/json' };
  }

  async function call(path: string, init: RequestInit = {}) {
    const r = await fetch(`${API_BASE}${path}`, { ...init, headers: authHeaders() });
    if (r.status === 401) {
      saved = false;
      err = '访问令牌无效';
      throw new Error('401');
    }
    const d = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(d?.detail?.hint || d?.detail?.code || d?.error || `HTTP ${r.status}`);
    return d;
  }

  async function load() {
    err = '';
    try {
      status = await call('/api/oas/status');
      saved = true;
      const bs = await call('/api/oas/branches');
      branches = bs.branches || [];
      remote = status?.repo?.remotes?.[0]?.name || 'origin';
      branch = status?.repo?.branch || bs.current || '';
      syncRemoteUrl();
    } catch (e: any) {
      if (e?.message !== '401') err = String(e?.message ?? e);
    }
  }

  function syncRemoteUrl() {
    const r = (status?.repo?.remotes || []).find((x: any) => x.name === remote);
    remoteUrl = r?.url || '';
  }

  async function saveToken() {
    if (!token.trim()) return;
    localStorage.setItem(KEY, token.trim());
    await load();
    if (saved) onmessage('令牌有效，已加载 OAS 服务状态');
  }

  function clearToken() {
    localStorage.removeItem(KEY);
    token = '';
    saved = false;
    status = null;
  }

  async function run(name: string, fn: () => Promise<void>) {
    busy = name; err = '';
    try { await fn(); } catch (e: any) { err = String(e?.message ?? e); }
    finally { busy = ''; }
  }

  async function doFetch() {
    await run('fetch', async () => {
      const d = await call('/api/oas/fetch', { method: 'POST', body: JSON.stringify({ remote }) });
      onmessage(d.ok ? `已 fetch ${remote}` : `fetch 失败：${d.error}`);
      await load();
    });
  }

  async function doCheckout() {
    await run('checkout', async () => {
      const d = await call('/api/oas/checkout', { method: 'POST', body: JSON.stringify({ branch }) });
      onmessage(d.ok ? `已切换到 ${branch}` : `切换失败：${d.error}`);
      await load();
    });
  }

  async function doPull() {
    await run('pull', async () => {
      const d = await call('/api/oas/pull', { method: 'POST', body: JSON.stringify({ remote, branch }) });
      onmessage(d.ok ? `已快进到 ${d.head}：${d.subject}` : `更新失败：${d.error}`);
      await load();
    });
  }

  async function doRemote() {
    await run('remote', async () => {
      const d = await call('/api/oas/remote', { method: 'POST', body: JSON.stringify({ name: remote, url: remoteUrl }) });
      onmessage(d.ok ? `已更新 ${remote} 地址` : `更新失败：${d.error}`);
      await load();
    });
  }

  async function doAction(action: string) {
    await run(action, async () => {
      const d = await call('/api/oas/action', { method: 'POST', body: JSON.stringify({ action, force }) });
      onmessage(d.ok ? `已执行：${action}` : `${action} 失败：${d.error}`);
      await load();
    });
  }

  async function doUpdate() {
    await run('update', async () => {
      const d = await call('/api/oas/update', {
        method: 'POST',
        body: JSON.stringify({ remote, branch, restart, force }),
      });
      onmessage(d.ok
        ? `更新完成：${d.head_before} → ${d.head}${d.restarted ? '（已重启 OAS）' : ''}`
        : `更新失败：${d.error}`);
      await load();
    });
  }

  async function loadLogs() {
    await run('logs', async () => {
      const d = await call('/api/oas/logs?tail=160');
      logs = d.lines || [];
      showLogs = true;
    });
  }

  $effect(() => {
    const t = localStorage.getItem(KEY);
    if (t) { token = t; void load(); }
  });
</script>

<div class="space-y-3">
  {#if err}
    <div class="text-[12px] text-[var(--red)] border border-[var(--red)]/40 rounded-md px-3 py-2">{err}</div>
  {/if}

  {#if !saved}
    <div class="rounded-[var(--r)] border border-[var(--line)] bg-[var(--panel)] p-4">
      <div class="text-[12.5px] font-medium mb-1">访问令牌</div>
      <div class="text-[11px] text-[var(--dim2)] mb-2">
        网关默认监听 0.0.0.0，所以启停/更新 OAS 需要 token。
        在宿主机查看：<code class="font-mono">cat /root/oas-gate/gateway/oas-service.json</code> 里的 <code class="font-mono">token</code>。
      </div>
      <div class="flex gap-2">
        <input type="password" bind:value={token} placeholder="粘贴 token"
          class="flex-1 bg-[var(--panel2)] border border-[var(--line)] rounded-md px-2 py-1.5 text-[12.5px] font-mono" />
        <button class="text-[12px] px-3 py-1.5 rounded-md bg-[var(--violet)] text-white"
          onclick={saveToken}>保存并连接</button>
      </div>
    </div>
  {:else if status}
    <div class="rounded-[var(--r)] border border-[var(--line)] bg-[var(--panel)] p-4">
      <div class="flex items-center gap-2 mb-2 flex-wrap">
        <span class="text-[12.5px] font-medium">OAS 服务</span>
        <span class="text-[10.5px] px-1.5 py-0.5 rounded {status.container?.running ? 'bg-[var(--green)]/15 text-[var(--green)]' : 'bg-[var(--red)]/15 text-[var(--red)]'}">
          {status.container?.status || 'unknown'}
        </span>
        <span class="text-[10.5px] text-[var(--dim2)] font-mono">{status.container?.image || ''}</span>
        <span class="ml-auto text-[10.5px] text-[var(--dim2)]">
          {status.idle ? '账号空闲' : '有任务在跑'}
        </span>
        <button class="text-[10.5px] text-[var(--dim2)] hover:text-[var(--text)]" onclick={clearToken}>清除令牌</button>
      </div>
      <div class="grid grid-cols-2 sm:grid-cols-4 gap-2 text-[11.5px]">
        <div><div class="text-[10px] text-[var(--dim2)]">分支</div><div class="font-mono truncate">{status.repo?.branch}</div></div>
        <div><div class="text-[10px] text-[var(--dim2)]">HEAD</div><div class="font-mono">{status.repo?.head}</div></div>
        <div><div class="text-[10px] text-[var(--dim2)]">工作区</div><div class={status.repo?.dirty ? 'text-[var(--amber)]' : 'text-[var(--green)]'}>{status.repo?.dirty ? '有改动' : '干净'}</div></div>
        <div><div class="text-[10px] text-[var(--dim2)]">路径</div><div class="font-mono truncate" title={status.repo?.path}>{status.repo?.path}</div></div>
      </div>
      <div class="text-[10.5px] text-[var(--dim2)] mt-2 truncate">{status.repo?.subject}</div>
      <div class="flex flex-wrap gap-2 mt-3">
        <button class="text-[11.5px] px-2.5 py-1.5 rounded border border-[var(--line)]"
          disabled={!!busy} onclick={() => doAction('restart')}>重启 OAS</button>
        <button class="text-[11.5px] px-2.5 py-1.5 rounded border border-[var(--line)]"
          disabled={!!busy} onclick={() => doAction('stop')}>停止</button>
        <button class="text-[11.5px] px-2.5 py-1.5 rounded border border-[var(--line)]"
          disabled={!!busy} onclick={() => doAction('start')}>启动</button>
        <button class="text-[11.5px] px-2.5 py-1.5 rounded border border-[var(--line)]"
          disabled={!!busy} onclick={loadLogs}>{showLogs ? '刷新日志' : '查看日志'}</button>
      </div>
    </div>

    <div class="rounded-[var(--r)] border border-[var(--line)] bg-[var(--panel)] p-4">
      <div class="text-[12.5px] font-medium mb-2">仓库与分支</div>
      <div class="grid grid-cols-1 sm:grid-cols-2 gap-2">
        <label class="text-[11px]">
          <span class="text-[var(--dim2)]">remote</span>
          <select bind:value={remote} onchange={syncRemoteUrl}
            class="w-full mt-0.5 bg-[var(--panel2)] border border-[var(--line)] rounded-md px-2 py-1.5 text-[12px] font-mono">
            {#each status.repo?.remotes ?? [] as r}
              <option value={r.name}>{r.name}</option>
            {/each}
          </select>
        </label>
        <label class="text-[11px]">
          <span class="text-[var(--dim2)]">分支</span>
          <select bind:value={branch}
            class="w-full mt-0.5 bg-[var(--panel2)] border border-[var(--line)] rounded-md px-2 py-1.5 text-[12px] font-mono">
            {#each branches as b}
              <option value={b}>{b}</option>
            {/each}
          </select>
        </label>
      </div>
      <div class="flex gap-2 mt-2">
        <input bind:value={remoteUrl} placeholder="remote 地址（https:// 或 git@）"
          class="flex-1 bg-[var(--panel2)] border border-[var(--line)] rounded-md px-2 py-1.5 text-[11.5px] font-mono" />
        <button class="text-[11.5px] px-2.5 py-1.5 rounded border border-[var(--line)]"
          disabled={!!busy} onclick={doRemote}>保存地址</button>
      </div>
      <div class="flex flex-wrap gap-2 mt-2">
        <button class="text-[11.5px] px-2.5 py-1.5 rounded border border-[var(--line)]"
          disabled={!!busy} onclick={doFetch}>fetch</button>
        <button class="text-[11.5px] px-2.5 py-1.5 rounded border border-[var(--line)]"
          disabled={!!busy} onclick={doCheckout}>切换分支</button>
        <button class="text-[11.5px] px-2.5 py-1.5 rounded border border-[var(--line)]"
          disabled={!!busy} onclick={doPull}>快进更新</button>
        <button class="text-[11.5px] px-2.5 py-1.5 rounded border border-[var(--violet)]/50 text-[var(--violet)]"
          disabled={!!busy} onclick={doUpdate}>更新并重启</button>
      </div>
      <div class="flex flex-wrap items-center gap-3 mt-2 text-[10.5px] text-[var(--dim2)]">
        <label class="flex items-center gap-1"><input type="checkbox" bind:checked={restart} /> 更新后重启 OAS</label>
        <label class="flex items-center gap-1"><input type="checkbox" bind:checked={force} /> 有任务也强制重启</label>
        <span>更新只做 fast-forward，分叉会拒绝。</span>
      </div>
      {#if busy}<div class="text-[10.5px] text-[var(--dim2)] mt-2">执行中：{busy}…</div>{/if}
    </div>

    {#if showLogs}
      <div class="rounded-[var(--r)] border border-[var(--line)] bg-[var(--panel)] p-4">
        <div class="text-[12.5px] font-medium mb-2">最近日志</div>
        <pre class="text-[10.5px] leading-[15px] font-mono whitespace-pre-wrap break-all max-h-[320px] overflow-y-auto text-[var(--dim)]">{logs.join('\n')}</pre>
      </div>
    {/if}
  {/if}
</div>
