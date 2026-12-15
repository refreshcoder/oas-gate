<script lang="ts">
  /**
   * OAS 服务托管：状态 / 启停 / 仓库与分支切换 / 更新 / 日志。
   *
   * OAS 管理与 OASGate 同源，不再要求访问令牌。
   * 更新只做 fast-forward，分叉会拒绝；重启前要求账号空闲（可强制）。
   */
  import { API_BASE } from '../lib/commands';
  import ErrorTrace from './ErrorTrace.svelte';

  let { onmessage = (_m: string) => {} }: { onmessage?: (m: string) => void } = $props();

  let busy = $state('');
  let err = $state('');
  let status = $state<any>(null);
  let overview = $state<any>(null);
  let branches = $state<string[]>([]);
  let remote = $state('origin');
  let branch = $state('');
  let remoteUrl = $state('');
  let logs = $state<string[]>([]);
  let versions = $state<any>(null);
  let selectedRef = $state('');
  let showLogs = $state(false);
  let restart = $state(true);
  let force = $state(false);
  let usePatches = $state(false);
  let auto = $state<any>(null);
  let autoMsg = $state('');

  async function call(path: string, init: RequestInit = {}) {
    const r = await fetch(`${API_BASE}${path}`, {
      ...init,
      headers: { 'Content-Type': 'application/json', ...(init.headers || {}) },
    });
    const d = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(d?.detail?.hint || d?.detail?.code || d?.error || `HTTP ${r.status}`);
    return d;
  }

  async function loadOverview() {
    try {
      const r = await fetch(`${API_BASE}/api/oas/overview`);
      if (r.ok) overview = await r.json();
    } catch { /* 概览失败不阻塞主面板 */ }
  }

  async function load() {
    err = '';
    try {
      status = await call('/api/oas/status');
      const bs = await call('/api/oas/branches');
      branches = bs.branches || [];
      remote = status?.settings?.remote || status?.repo?.remotes?.[0]?.name || 'upstream';
      branch = status?.settings?.branch || status?.repo?.branch || bs.current || '';
      syncRemoteUrl();
      await loadVersions(false);
    } catch (e: any) {
      err = String(e?.message ?? e);
    }
  }

  function syncRemoteUrl() {
    const r = (status?.repo?.remotes || []).find((x: any) => x.name === remote);
    remoteUrl = r?.url || '';
  }

  async function loadAuto() {
    try {
      const r = await fetch(`${API_BASE}/api/oas/auto-update`);
      if (r.ok) auto = await r.json();
    } catch { /* 自动更新状态不影响手动面板 */ }
  }

  async function saveAuto() {
    autoMsg = '';
    try {
      const r = await fetch(`${API_BASE}/api/oas/auto-update`, {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(auto?.settings || {}),
      });
      const d = await r.json();
      if (!r.ok) throw new Error(d?.detail?.message || `HTTP ${r.status}`);
      auto = { ...(auto || {}), settings: d.settings };
      autoMsg = '自动更新设置已保存';
    } catch (e: any) { autoMsg = String(e?.message ?? e); }
  }

  async function runAuto() {
    autoMsg = '正在检查上游…';
    try {
      const r = await fetch(`${API_BASE}/api/oas/auto-update/run`, {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({}),
      });
      const d = await r.json();
      auto = { ...(auto || {}), last: d };
      autoMsg = d.ok ? (d.message || '已更新') : (d.error || '更新失败');
      await load();
    } catch (e: any) { autoMsg = String(e?.message ?? e); }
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

  async function doResetPatches() {
    await run('patches-reset', async () => {
      const d = await call('/api/oas/patches/reset', {
        method: 'POST',
        body: JSON.stringify({ restart, force }),
      });
      onmessage(d.ok
        ? `补丁已移除，回到 base${d.restarted ? '（已重启 OAS）' : ''}`
        : `移除补丁失败：${d.error}`);
      await load();
    });
  }

  async function doApplyPatches() {
    await run('patches', async () => {
      const d = await call('/api/oas/patches/apply', {
        method: 'POST',
        body: JSON.stringify({ restart, force }),
      });
      onmessage(d.ok
        ? `补丁已应用：${d.applied}/${d.total}${d.restarted ? '（已重启 OAS）' : ''}`
        : `补丁应用失败：${d.error}`);
      await load();
    });
  }

  async function doUpdate() {
    await run('update', async () => {
      const d = await call('/api/oas/update', {
        method: 'POST',
        body: JSON.stringify({ remote, branch, restart, force, patches: usePatches }),
      });
      onmessage(d.ok
        ? `更新完成：${d.head_before} → ${d.head}${d.restarted ? '（已重启 OAS）' : ''}`
        : `更新失败：${d.error}`);
      await load();
    });
  }

  async function loadVersions(fetchFirst = false) {
    try {
      const q = new URLSearchParams({ remote: remote || 'origin', branch: branch || '', fetch: fetchFirst ? '1' : '0' });
      versions = await call(`/api/oas/versions?${q.toString()}`);
      if (!selectedRef) selectedRef = versions?.remote?.head || versions?.current?.head || '';
    } catch (e: any) {
      err = String(e?.message ?? e);
    }
  }

  async function doSwitchVersion(ref: string) {
    if (!ref) return;
    await run('switch', async () => {
      const d = await call('/api/oas/version', {
        method: 'POST',
        body: JSON.stringify({ ref, restart, force, patches: usePatches }),
      });
      onmessage(d.ok
        ? `已切换到 ${ref}（${d.switched?.head}）${d.restarted ? '，OAS 已重启' : ''}`
        : `切换失败：${d.error}`);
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
    void loadOverview();
    void load();
    void loadAuto();
  });
</script>

<div class="space-y-3">
  {#if err}
    <div class="text-[12px] text-[var(--red)] border border-[var(--red)]/40 rounded-md px-3 py-2">{err}</div>
  {/if}

  {#if overview}
    <div class="rounded-[var(--r)] border border-[var(--line)] bg-[var(--panel)] p-4">
      <div class="flex items-center gap-2 mb-2 flex-wrap">
        <span class="text-[12.5px] font-medium">OAS 当前状态</span>
        <span class="text-[10.5px] px-1.5 py-0.5 rounded {overview.container?.running ? 'bg-[var(--green)]/15 text-[var(--green)]' : 'bg-[var(--red)]/15 text-[var(--red)]'}">
          {overview.container?.status || 'unknown'}
        </span>
        {#if overview.container?.supervised}
          <span class="text-[10.5px] text-[var(--violet)]">gateway 托管</span>
        {/if}
        <span class="ml-auto text-[10.5px] text-[var(--dim2)]">
          {overview.idle ? '账号空闲' : '有任务在跑'}
        </span>
      </div>
      <div class="grid grid-cols-2 sm:grid-cols-4 gap-2 text-[11.5px]">
        <div><div class="text-[10px] text-[var(--dim2)]">分支</div><div class="font-mono truncate">{overview.repo?.branch}</div></div>
        <div><div class="text-[10px] text-[var(--dim2)]">HEAD</div><div class="font-mono">{overview.repo?.head}</div></div>
        <div><div class="text-[10px] text-[var(--dim2)]">工作区</div><div class={overview.repo?.dirty ? 'text-[var(--amber)]' : 'text-[var(--green)]'}>{overview.repo?.dirty ? '有改动' : '干净'}</div></div>
        <div><div class="text-[10px] text-[var(--dim2)]">当前提交</div><div class="truncate" title={overview.repo?.subject}>{overview.repo?.subject}</div></div>
      </div>
      <div class="text-[10.5px] text-[var(--dim2)] mt-2">
        与 OASGate 同源，可直接执行：重启/停止 · 仓库与分支 · 版本管理（tag/commit 切换、回滚） · 日志 · 更新并重启。
      </div>
    </div>
  {/if}

  {#if status}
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
      <div class="flex items-center gap-2 mb-2">
        <span class="text-[12.5px] font-medium">自动更新 OAS</span>
        <span class="text-[10px] px-1.5 py-0.5 rounded {auto?.settings?.enabled ? 'bg-[var(--green)]/15 text-[var(--green)]' : 'bg-[var(--panel2)] text-[var(--dim2)]'}">
          {auto?.settings?.enabled ? '已启用' : '已关闭'}
        </span>
      </div>
      <div class="text-[10.5px] text-[var(--dim2)] mb-2">
        每天在设定时间窗口内更新外部源 <code class="font-mono">upstream/dev</code>，自动重新应用 oas-gate 补丁；
        失败会回滚并保留旧版本。只在账号空闲时执行。
      </div>
      {#if auto?.settings}
        <div class="flex flex-wrap items-center gap-2 text-[11.5px]">
          <label class="flex items-center gap-1"><input type="checkbox" bind:checked={auto.settings.enabled} /> 启用</label>
          <label class="flex items-center gap-1">时间
            <input type="time" bind:value={auto.settings.at} class="bg-[var(--panel2)] border border-[var(--line)] rounded px-1.5 py-1" />
          </label>
          <label class="flex items-center gap-1">remote
            <input bind:value={auto.settings.remote} class="w-24 bg-[var(--panel2)] border border-[var(--line)] rounded px-1.5 py-1 font-mono" />
          </label>
          <label class="flex items-center gap-1">branch
            <input bind:value={auto.settings.branch} class="w-24 bg-[var(--panel2)] border border-[var(--line)] rounded px-1.5 py-1 font-mono" />
          </label>
          <button class="px-2 py-1 rounded border border-[var(--line)]" onclick={saveAuto}>保存设置</button>
          <button class="px-2 py-1 rounded border border-[var(--violet)]/50 text-[var(--violet)]" onclick={runAuto}>检查并立即更新</button>
        </div>
      {/if}
      {#if autoMsg}<div class="text-[10.5px] text-[var(--amber)] mt-2">{autoMsg}</div>{/if}
      {#if auto?.last}
        <div class="text-[10.5px] mt-2 {auto.last.ok ? 'text-[var(--green)]' : 'text-[var(--red)]'}">
          上次：{auto.last.ok ? '成功' : '失败'} · {auto.last.message || auto.last.error || ''}
          {#if auto.last.at}<span class="text-[var(--dim2)]"> · {auto.last.at}</span>{/if}
        </div>
      {/if}
    </div>

    {#if status.repo?.patches}
      {@const ps = status.repo.patches}
      <div class="rounded-[var(--r)] border border-[var(--line)] bg-[var(--panel)] p-4">
        <div class="flex items-center gap-2 mb-2 flex-wrap">
          <span class="text-[12.5px] font-medium">外部补丁</span>
          <span class="text-[10px] px-1.5 py-0.5 rounded {ps.state === 'applied' ? 'bg-[var(--green)]/15 text-[var(--green)]' : ps.state === 'clean' ? 'bg-[var(--blue)]/15 text-[var(--blue)]' : 'bg-[var(--amber)]/15 text-[var(--amber)]'}">
            {ps.state}
          </span>
          <span class="text-[10.5px] text-[var(--dim2)] font-mono">{ps.applied}/{ps.total} applied</span>
          <span class="ml-auto text-[10px] text-[var(--dim2)] font-mono truncate" title={ps.dir}>{ps.dir}</span>
        </div>
        <div class="grid grid-cols-1 sm:grid-cols-2 gap-1 text-[10.5px] font-mono text-[var(--dim2)]">
          <div>base <span class="text-[var(--dim)]">{ps.base?.slice(0, 12)}</span></div>
          <div>HEAD <span class="text-[var(--dim)]">{ps.head?.slice(0, 12)}</span></div>
        </div>
        {#if ps.state === 'unmanaged'}
          <div class="text-[10.5px] text-[var(--amber)] mt-2">
            当前 HEAD 不是 manifest base：补丁集未启用。切到 base 后再应用，或继续使用 local-patches。
          </div>
        {:else if ps.error}
          <div class="text-[10.5px] text-[var(--red)] mt-2">{ps.error}</div>
        {/if}
        <div class="mt-2 space-y-1">
          {#each ps.patches ?? [] as p}
            <div class="flex items-center gap-2 text-[10.5px]">
              <span class={p.applied ? 'text-[var(--green)]' : 'text-[var(--dim2)]'}>{p.applied ? '✓' : '·'}</span>
              <span class="font-mono text-[var(--dim2)]">{p.file}</span>
              <span class="truncate text-[var(--dim)]">{p.description}</span>
            </div>
          {/each}
        </div>
        {#if ps.state === 'clean'}
          <div class="mt-2 flex items-center gap-2">
            <button class="text-[11px] px-2.5 py-1 rounded border border-[var(--violet)]/50 text-[var(--violet)]"
              disabled={!!busy} onclick={doApplyPatches}>应用补丁并重启</button>
            <span class="text-[10px] text-[var(--dim2)]">要求账号空闲；失败会自动回滚</span>
          </div>
        {:else if ps.state === 'applied' || ps.state === 'partial'}
          <div class="mt-2 flex items-center gap-2">
            <button class="text-[11px] px-2.5 py-1 rounded border border-[var(--amber)]/50 text-[var(--amber)]"
              disabled={!!busy} onclick={doResetPatches}>移除补丁回到 base</button>
            <span class="text-[10px] text-[var(--dim2)]">移除后才能切 tag/commit；失败会恢复补丁</span>
          </div>
        {/if}
      </div>
    {/if}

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
        <label class="flex items-center gap-1"><input type="checkbox" bind:checked={usePatches} /> 更新/切换后应用外部补丁</label>
        <span>更新只做 fast-forward，分叉会拒绝。</span>
      </div>
      {#if busy}<div class="text-[10.5px] text-[var(--dim2)] mt-2">执行中：{busy}…</div>{/if}
    </div>

    <div class="rounded-[var(--r)] border border-[var(--line)] bg-[var(--panel)] p-4">
      <div class="flex items-center gap-2 mb-2">
        <span class="text-[12.5px] font-medium">版本管理</span>
        <span class="text-[10.5px] text-[var(--dim2)] font-mono">
          {versions?.current?.head || status.repo?.head}
        </span>
        {#if versions?.remote}
          <span class="text-[10.5px] text-[var(--dim2)]">
            远端 {versions.remote.name}/{versions.remote.branch}
            {#if versions.remote.behind > 0}<span class="text-[var(--amber)]">落后 {versions.remote.behind}</span>{/if}
            {#if versions.remote.ahead > 0}<span class="text-[var(--violet)]">领先 {versions.remote.ahead}</span>{/if}
          </span>
        {/if}
        <button class="ml-auto text-[10.5px] px-2 py-1 rounded border border-[var(--line)]"
          disabled={!!busy} onclick={() => loadVersions(true)}>刷新版本</button>
      </div>
      <div class="text-[10.5px] text-[var(--dim2)] mb-2 truncate">
        {versions?.current?.subject || status.repo?.subject}
        {#if versions?.current?.branch === 'HEAD'}<span class="text-[var(--amber)]">（detached）</span>{/if}
      </div>
      <div class="flex flex-wrap gap-2 items-center">
        <select bind:value={selectedRef}
          class="flex-1 min-w-[220px] bg-[var(--panel2)] border border-[var(--line)] rounded-md px-2 py-1.5 text-[11.5px] font-mono">
          {#if versions?.remote?.head}
            <option value={versions.remote.head}>远端最新 {versions.remote.head} · {versions.remote.subject}</option>
          {/if}
          {#each versions?.tags ?? [] as t}
            <option value={t.ref}>tag {t.ref} · {t.commit} · {t.subject}</option>
          {/each}
          {#each versions?.commits ?? [] as c}
            <option value={c.ref}>{c.ref} · {c.date} · {c.subject}</option>
          {/each}
        </select>
        <button class="text-[11.5px] px-2.5 py-1.5 rounded border border-[var(--violet)]/50 text-[var(--violet)]"
          disabled={!!busy || !selectedRef} onclick={() => doSwitchVersion(selectedRef)}>切换并重启</button>
      </div>
      <div class="mt-3">
        <div class="text-[10.5px] text-[var(--dim2)] mb-1">最近切换</div>
        {#if (versions?.history ?? []).length === 0}
          <div class="text-[10.5px] text-[var(--dim2)]">还没有记录</div>
        {:else}
          <div class="space-y-1 max-h-[120px] overflow-y-auto">
            {#each versions.history as h}
              <div class="flex items-center gap-2 text-[10.5px]">
                <span class="font-mono text-[var(--dim)]">{h.commit || '?'}</span>
                <span class="text-[var(--dim2)]">{h.action === 'switch' ? '切换' : '更新'}</span>
                <span class="truncate flex-1">{h.subject}</span>
                <span class="text-[var(--dim2)]">{h.at?.slice(0, 16)}</span>
                {#if h.commit}
                  <button class="px-1.5 py-0.5 rounded border border-[var(--line)]"
                    disabled={!!busy} onclick={() => doSwitchVersion(h.commit)}>回到</button>
                {/if}
              </div>
            {/each}
          </div>
        {/if}
      </div>
    </div>

    <div class="rounded-[var(--r)] border border-[var(--line)] bg-[var(--panel)] p-4">
      <div class="flex items-center gap-2 mb-2">
        <span class="text-[12.5px] font-medium">OAS 全局错误</span>
        <span class="text-[10.5px] text-[var(--dim2)]">父进程/无配置身份的日志，不归到任何账号</span>
      </div>
      <ErrorTrace scope="global" />
    </div>

    {#if showLogs}
      <div class="rounded-[var(--r)] border border-[var(--line)] bg-[var(--panel)] p-4">
        <div class="text-[12.5px] font-medium mb-2">最近日志</div>
        <pre class="text-[10.5px] leading-[15px] font-mono whitespace-pre-wrap break-all max-h-[320px] overflow-y-auto text-[var(--dim)]">{logs.join('\n')}</pre>
      </div>
    {/if}
  {/if}
</div>
