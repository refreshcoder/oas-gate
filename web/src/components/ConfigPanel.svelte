<script lang="ts">
  /**
   * 配置页：schema 驱动表单（UI-SPEC §4.5）
   *
   * 三层结构：[搜索] [预设] [原始 JSON]
   *           ▾ 分组（默认展开常用，其余折叠）
   *           sticky 底部批次条：已应用 / 需重启
   */
  import { untrack } from 'svelte';
  import ConfigRow from './ConfigRow.svelte';
  import {
    flatten, isEnabled, validateItem, diffPending, applyPreset,
    presetNames, matchItems,
    type SchemaItem, type SchemaGroup, type FormSchema, type PendingChange,
  } from '../lib/form';
  import { API_BASE } from '../lib/commands';
  import {
    promoteToAwaiting, mergeAwaiting, clearAwaiting, undoValues, restartSummary,
    type AwaitingRestart,
  } from '../lib/restart';

  let {
    aid,
    accName,
    onpublish,
    canWrite = true,
    canHotload = false,
    writeReason = '',
    focusTask = '',
    focusNonce = 0,
  }: {
    aid: string;
    accName: string;
    onpublish: (msg: string) => void;
    /** 允许写配置（config 目录可写且在线） */
    canWrite?: boolean;
    /** 改完能热加载（OAS_SERVER_URL 通） */
    canHotload?: boolean;
    /** 不可写时给用户看的原因 */
    writeReason?: string;
    /** 从任务卡片进入时，滚动到该任务对应的 schema 分组 */
    focusTask?: string;
    focusNonce?: number;
  } = $props();

  let schema = $state<FormSchema | null>(null);
  let loading = $state(true);
  let loadError = $state<string | null>(null);

  let values = $state<Record<string, unknown>>({});
  let baseline = $state<Record<string, unknown>>({});
  let rev = $state('');

  let q = $state('');
  let openGroups = $state<Set<string>>(new Set());
  let appliedPreset = $state<Record<string, string>>({});
  let saving = $state(false);
  /** 保存前先看 diff：默认不直接写 OAS */
  let reviewOpen = $state(false);
  let showRaw = $state(false);
  /** 已保存、但引擎仍在跑旧值的改动（批次条的核心） */
  let awaiting = $state<AwaitingRestart[]>([]);
  /** 重启进行中 */
  let restarting = $state(false);
  /** 已保存的值副本：撤销时用来回滚配置 */
  let savedValues = $state<Record<string, unknown>>({});
  let focusedGroup = $state<string | null>(null);

  const items = $derived<Record<string, SchemaItem>>(schema ? flatten(schema.groups) : {});

  const pending = $derived<PendingChange[]>(diffPending(items, baseline, values));
  const errors = $derived.by(() => {
    const out: Record<string, string> = {};
    for (const [k, it] of Object.entries(items)) {
      if (!isEnabled(it, values)) continue;
      const e = validateItem(it, values[k]);
      if (e) out[k] = e;
    }
    return out;
  });
  const hitGroups = $derived(schema ? matchItems(schema.groups, q) : []);
  const presets = $derived(presetNames(items));

  async function load() {
    loading = true;
    loadError = null;
    try {
      // 一份接口拿全：字段 + 当前值 + 中文标签都来自 OAS 活模型。
      // 旧实现拉 args.json（旧任务集的构建产物）再用 key 后缀去猜值，
      // 结果是页面上全是幽灵任务的默认值。
      const sr = await fetch(`${API_BASE}/api/accounts/${aid}/schema`);
      if (!sr.ok) throw new Error((await sr.json())?.detail?.message ?? '读取配置失败');
      schema = await sr.json();

      const merged: Record<string, unknown> = {};
      for (const [k, it] of Object.entries(flatten(schema!.groups))) merged[k] = it.value;
      values = merged;
      baseline = { ...merged };
      rev = schema!.rev ?? '';

      // 默认展开：后端标了 defaultOpen 的组（目前只有「常用」）
      // 之前是硬编码"前两个"，但组顺序一变就展开错东西。
      openGroups = new Set(
        schema!.groups.filter((g: any) => g.defaultOpen).map((g: any) => g.id),
      );
    } catch (e: any) {
      loadError = String(e?.message ?? e);
    } finally {
      loading = false;
    }
  }

  $effect(() => {
    if (aid) load();
  });

  // 任务卡片「高级配置」：等 schema 加载完后展开并滚到对应分组。
  $effect(() => {
    const task = focusTask;
    const _nonce = focusNonce; // 同一个任务重复点击也要重新定位
    if (!task || !schema) return;
    // schema group id 是 CamelCase（Orochi.orochi_config），任务中心用 snake_case（orochi）。
    const norm = (x: string) => String(x).replace(/_/g, '').toLowerCase();
    const groups = schema.groups
      .filter((g) => norm(g.id.split('.')[0]) === norm(task))
      .sort((a, b) => (a.id.endsWith('.scheduler') ? 1 : 0) - (b.id.endsWith('.scheduler') ? 1 : 0));
    if (!groups.length) return;
    q = '';
    const previous = untrack(() => openGroups);
    openGroups = new Set([...previous, ...groups.map((g) => g.id)]);
    const target = groups[0].id;
    focusedGroup = target;
    requestAnimationFrame(() => {
      document.querySelector(`[data-group="${target}"]`)?.scrollIntoView({
        block: 'start', behavior: 'smooth',
      });
    });
    const t = setTimeout(() => { focusedGroup = null; }, 2200);
    return () => clearTimeout(t);
  });

  /** 通知配置藏在 Script.error 组里；给一个显式入口，展开并滚动到字段。 */
  function openNotify() {
    const key = Object.keys(items).find((k) => k.endsWith('.notify_config'));
    if (!key) {
      onpublish('当前 OAS 配置里没有通知字段');
      return;
    }
    const gid = key.split('.').slice(0, 2).join('.');
    openGroups = new Set([...openGroups, gid]);
    showRaw = false;
    requestAnimationFrame(() => {
      document.querySelector(`[data-key="${key}"]`)?.scrollIntoView({ block: 'center', behavior: 'smooth' });
    });
    onpublish('已展开「通知渠道」，修改后记得保存');
  }

  function toggleGroup(id: string) {
    const next = new Set(openGroups);
    next.has(id) ? next.delete(id) : next.add(id);
    openGroups = next;
  }

  function usePreset(name: string) {
    const patch = applyPreset(items, name);
    if (!Object.keys(patch).length) {
      onpublish(`没有配置项支持预设「${name}」`);
      return;
    }
    values = { ...values, ...patch };
    appliedPreset = { ...appliedPreset, [name]: name };
    onpublish(`已套用「${name}」（${Object.keys(patch).length} 项），可撤销`);
  }

  function undoPreset(name: string) {
    // 整体回滚：恢复 baseline 里对应的值
    const patch: Record<string, unknown> = {};
    for (const k of Object.keys(values)) patch[k] = baseline[k];
    values = patch;
    const { [name]: _, ...rest } = appliedPreset;
    appliedPreset = rest;
    onpublish(`已撤销「${name}」`);
  }

  function fmtValue(v: unknown): string {
    if (typeof v === 'boolean') return v ? '开' : '关';
    if (v === '' || v === null || v === undefined) return '（空）';
    return String(v);
  }

  function requestSave() {
    const bad = Object.keys(errors);
    if (bad.length) {
      onpublish(`${bad.length} 项校验未通过，已定位到第一项`);
      document.querySelector(`[data-key="${bad[0]}"]`)?.scrollIntoView({ block: 'center' });
      return;
    }
    if (!pending.length) return;
    reviewOpen = true;
  }

  async function save() {
    const bad = Object.keys(errors);
    if (bad.length) {
      onpublish(`${bad.length} 项校验未通过，已定位到第一项`);
      document.querySelector(`[data-key="${bad[0]}"]`)?.scrollIntoView({ block: 'center' });
      return;
    }
    if (!pending.length) return;
    saving = true;
    try {
      const payload: Record<string, unknown> = {};
      for (const c of pending) payload[c.key] = c.to;
      const r = await fetch(`${API_BASE}/api/accounts/${aid}/config`, {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ values: payload, base_rev: rev }),
      });
      if (r.status === 409) {
        const d = (await r.json()).detail;
        onpublish(`配置已在别处被修改（${d?.message ?? '版本冲突'}），请刷新`);
        return;
      }
      if (!r.ok) {
        const d = await r.json().catch(() => ({}));
        onpublish(`保存失败：${d?.detail?.message ?? r.status}`);
        return;
      }
      const res = await r.json();
      const promoted = promoteToAwaiting(pending);
      const nRestart = promoted.length;
      // 保存前记下"即将生效"的值，撤销时写回
      if (nRestart) {
        savedValues = { ...savedValues, ...Object.fromEntries(promoted.map((a) => [a.key, a.savedValue])) };
        awaiting = mergeAwaiting(awaiting, promoted);
      }
      baseline = { ...values };
      rev = res.rev;
      const hot = res.hotloaded;
      const suffix = nRestart
        ? `，其中 ${nRestart} 项需重启任务后生效`
        : hot
          ? '，已通知引擎热加载'
          : '（引擎未连接，需重启后生效）';
      onpublish(`已保存 ${res.applied.length} 项${suffix}`);
      reviewOpen = false;
    } finally {
      saving = false;
    }
  }

  /** 立即重启：走与处方动作相同的 action 通道，结果由 action.result 确认 */
  async function restartNow() {
    restarting = true;
    try {
      const r = await fetch(`${API_BASE}/api/accounts/${aid}/actions/reconnect`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', 'Idempotency-Key': crypto.randomUUID?.() ?? `k-${Date.now()}` },
        body: JSON.stringify({}),
      });
      if (!r.ok) {
        const d = await r.json().catch(() => ({}));
        onpublish(`重启失败：${d?.detail?.message ?? r.status}`);
        return;
      }
      // 202 只是受理，真正的成败等 action.result；这里先乐观清空并提示
      awaiting = clearAwaiting();
      onpublish('已提交重启，等待引擎确认…');
    } finally {
      restarting = false;
    }
  }

  /** 撤销：把配置写回"生效中"的旧值 */
  async function undoSaved() {
    const back = undoValues(awaiting, savedValues);
    if (!Object.keys(back).length) { awaiting = clearAwaiting(); return; }
    saving = true;
    try {
      const r = await fetch(`${API_BASE}/api/accounts/${aid}/config`, {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ values: back, base_rev: rev }),
      });
      if (!r.ok) {
        onpublish(`撤销失败：${(await r.json().catch(() => ({})))?.detail?.message ?? r.status}`);
        return;
      }
      rev = (await r.json()).rev;
      values = { ...values, ...back };
      baseline = { ...baseline, ...back };
      awaiting = clearAwaiting();
      onpublish(`已撤销 ${Object.keys(back).length} 项待生效改动`);
    } finally {
      saving = false;
    }
  }

  /** 「稍后」：只是收起，不清空——切账号回来还在 */
  let barCollapsed = $state(false);

  function discard() {
    values = { ...baseline };
    appliedPreset = {};
    reviewOpen = false;
    onpublish('已放弃未保存的改动');
  }
</script>

<div class="rounded-[var(--r)] border border-[var(--line)] bg-[var(--panel)] p-4">
  {#if loading}
    <div class="space-y-2">
      {#each Array(6) as _}<div class="h-8 rounded bg-[var(--panel2)] animate-pulse"></div>{/each}
    </div>
  {:else if loadError}
    <div class="text-[12.5px] text-[var(--red)]">
      读不到配置 schema：{loadError}
      <div class="text-[11px] text-[var(--dim2)] mt-1">
        OAS server 暂时不可达。gateway 会自动尝试重启；也可以点「重试」再拉一次 schema。
      </div>
      <button class="mt-2 text-[11.5px] px-2.5 py-1 rounded-md border border-[var(--line)] text-[var(--text)]"
        onclick={load}>重试</button>
    </div>
  {:else if schema}
    <!-- 工具条 -->
    <div class="flex flex-wrap items-center gap-2 mb-3">
      <input
        bind:value={q}
        class="flex-1 min-w-[160px] text-[12.5px] px-3 py-1.5 rounded-lg bg-[var(--panel2)] border border-[var(--line)] outline-none focus:border-[var(--blue)]"
        placeholder="搜索参数…"
      />
      {#each presets as p}
        <button
          class="text-[11.5px] px-2 py-1 rounded-md border border-[var(--line)] {appliedPreset[p] ? 'bg-[var(--panel2)] text-[var(--text)]' : 'text-[var(--dim)]'}"
          onclick={() => (appliedPreset[p] ? undoPreset(p) : usePreset(p))}
        >{appliedPreset[p] ? '撤销 ' : ''}{p}</button>
      {/each}
      <button class="text-[11.5px] px-2 py-1 rounded-md border border-[var(--line)] text-[var(--dim)]" onclick={openNotify}>
        通知渠道
      </button>
      <button class="text-[11.5px] px-2 py-1 rounded-md border border-[var(--line)] text-[var(--dim)]" onclick={() => (showRaw = !showRaw)}>
        {showRaw ? '收起原始 JSON' : '原始 JSON'}
      </button>
    </div>

    {#if showRaw}
      <pre class="text-[11px] font-mono bg-[var(--panel2)] rounded-lg p-3 mb-3 whitespace-pre-wrap break-all">{JSON.stringify(baseline, null, 2)}</pre>
    {/if}

    <!-- 分组 -->
    <div class="space-y-1">
      {#each schema.groups as g}
        {@const matching = hitGroups.find((h) => h.groupId === g.id)}
        {@const open = openGroups.has(g.id) || !!matching}
        <div class="rounded-lg border border-[var(--line)] {focusedGroup === g.id ? 'ring-1 ring-[var(--blue)] border-[var(--blue)]' : ''}" data-group={g.id}>
          <button class="w-full flex items-center gap-2 px-3 py-2 text-left" onclick={() => toggleGroup(g.id)}>
            <span class="text-[11px] text-[var(--dim2)]">{open ? '▾' : '▸'}</span>
            <span class="text-[12.5px] font-medium">{g.name}</span>
            <span class="text-[10.5px] text-[var(--dim2)]">({g.items.length})</span>
            <div class="flex-1"></div>
            {#if matching}<span class="text-[10px] px-1.5 py-0.5 rounded bg-[var(--amber)]/20 text-[var(--amber)]">命中 {matching.keys.length}</span>{/if}
          </button>
          {#if open}
            <div class="px-3 pb-2">
              {#each g.items as it}
                {@const enabled = isEnabled(it, values)}
                <div data-key={it.key}>
                  <ConfigRow
                    item={it}
                    value={values[it.key]}
                    error={errors[it.key] ?? null}
                    disabled={!enabled}
                    onchange={(v) => (values = { ...values, [it.key]: v })}
                  />
                  {#if !enabled}
                    <div class="text-[10.5px] text-[var(--dim2)] -mt-1 pb-1">依赖项未开启，此项已置灰</div>
                  {/if}
                </div>
              {/each}
            </div>
          {/if}
        </div>
      {/each}
    </div>

    <!-- sticky 批次条：编辑中 / 已保存待重启 两种形态 -->
    {@const editMode = pending.length > 0}
    {#if editMode || awaiting.length}
      <div class="sticky bottom-0 mt-3 -mx-4 -mb-4 px-4 py-2.5 bg-[var(--panel2)] border-t border-[var(--line2)]">
        {#if editMode}
          <div class="flex flex-wrap items-center gap-2">
            <span class="text-[12px]">
              待保存 <b class="font-mono">{pending.length}</b> 项
              {#if pending.filter((c) => c.requiresRestart).length}
                <span class="text-[var(--amber)]">· {pending.filter((c) => c.requiresRestart).length} 项需重启后生效</span>
              {/if}
              {#if Object.keys(errors).length}
                <span class="text-[var(--red)]">· {Object.keys(errors).length} 项有误</span>
              {/if}
            </span>
            <div class="flex-1"></div>
            <button class="text-[12px] px-2.5 py-1 rounded-md border border-[var(--line)] text-[var(--dim)]" onclick={discard}>放弃</button>
            {#if canWrite}
              <button
                class="text-[12px] px-2.5 py-1 rounded-md border border-[var(--line)] text-[var(--dim)]"
                disabled={saving || Object.keys(errors).length > 0}
                onclick={requestSave}
              >比较变更</button>
              <button
                class="text-[12px] px-3 py-1 rounded-md bg-[var(--green)] text-[#0b2a1a] font-medium disabled:opacity-50"
                disabled={saving || Object.keys(errors).length > 0}
                onclick={requestSave}
              >{saving ? '保存中…' : '保存…'}</button>
            {:else}
              <span class="text-[11.5px] text-[var(--dim2)]" title={writeReason}>只读（{writeReason || '当前环境不支持写入'}）</span>
            {/if}
          </div>
        {:else if !barCollapsed}
          <div class="flex flex-wrap items-center gap-2">
            <span class="text-[12px]">
              <span class="text-[var(--amber)]">✓ 已保存 <b class="font-mono">{awaiting.length}</b> 项，需重启任务后生效</span>
              {#if !canHotload}
                <span class="text-[11px] text-[var(--dim2)]">· 未接热加载，需手动重启引擎</span>
              {/if}
              <span class="text-[var(--dim2)]">（{restartSummary(awaiting)}）</span>
            </span>
            <div class="flex-1"></div>
            <button class="text-[12px] px-2.5 py-1 rounded-md border border-[var(--line)] text-[var(--dim)] disabled:opacity-50"
              disabled={saving} onclick={undoSaved}>撤销</button>
            <button class="text-[12px] px-2.5 py-1 rounded-md border border-[var(--line)] text-[var(--dim)]"
              onclick={() => (barCollapsed = true)}>稍后</button>
            <button
              class="text-[12px] px-3 py-1 rounded-md bg-[var(--amber)] text-[#2a1c00] font-medium disabled:opacity-50"
              disabled={restarting} onclick={restartNow}
            >{restarting ? '提交中…' : '立即重启'}</button>
          </div>
        {:else}
          <div class="flex items-center gap-2">
            <button class="text-[12px] text-[var(--amber)]" onclick={() => (barCollapsed = false)}>
              {awaiting.length} 项改动等待重启后生效（点击展开）
            </button>
            <div class="flex-1"></div>
            <button
              class="text-[12px] px-3 py-1 rounded-md bg-[var(--amber)] text-[#2a1c00] font-medium disabled:opacity-50"
              disabled={restarting} onclick={restartNow}
            >{restarting ? '提交中…' : '立即重启'}</button>
          </div>
        {/if}
      </div>
    {/if}
  {/if}

  {#if reviewOpen}
    <div class="fixed inset-0 z-[80] bg-black/50 flex items-center justify-center p-4" role="presentation" tabindex="-1"
      onclick={() => (reviewOpen = false)}
      onkeydown={(e) => { if (e.key === 'Escape') reviewOpen = false; }}>
      <div class="w-full max-w-[620px] max-h-[80vh] overflow-y-auto rounded-[var(--r)] border border-[var(--line2)] bg-[var(--panel)] shadow-2xl"
        role="dialog" aria-modal="true" aria-label="保存前变更对比" tabindex="-1"
        onclick={(e) => e.stopPropagation()}
        onkeydown={(e) => e.stopPropagation()}>
        <div class="flex items-center gap-2 px-4 py-3 border-b border-[var(--line)] sticky top-0 bg-[var(--panel)]">
          <span class="text-[13.5px] font-semibold">保存前确认</span>
          <span class="text-[11px] text-[var(--dim2)]">{pending.length} 项改动</span>
          {#if pending.some((c) => c.requiresRestart)}
            <span class="text-[10.5px] text-[var(--amber)]">· {pending.filter((c) => c.requiresRestart).length} 项需重启生效</span>
          {/if}
          <button class="ml-auto text-[var(--dim2)] hover:text-[var(--text)]" onclick={() => (reviewOpen = false)} aria-label="关闭">✕</button>
        </div>
        <div class="px-4 py-3">
          <div class="text-[11px] text-[var(--dim2)] mb-2">
            这些改动目前只暂存在浏览器里，尚未写入 OAS。确认后才会提交。
          </div>
          <div class="space-y-1.5">
            {#each pending as c}
              <div class="rounded-lg border border-[var(--line)] bg-[var(--panel2)]/60 px-3 py-2">
                <div class="flex items-center gap-2">
                  <span class="text-[12px] font-medium">{items[c.key]?.label || c.key}</span>
                  <span class="text-[10px] text-[var(--dim2)] font-mono">{c.key}</span>
                  {#if c.requiresRestart}
                    <span class="text-[10px] px-1.5 py-0.5 rounded bg-[var(--amber)]/15 text-[var(--amber)]">需重启</span>
                  {/if}
                </div>
                <div class="mt-1 flex items-center gap-2 text-[11px] font-mono">
                  <span class="text-[var(--red)] line-through break-all">{fmtValue(c.from)}</span>
                  <span class="text-[var(--dim2)]">→</span>
                  <span class="text-[var(--green)] break-all">{fmtValue(c.to)}</span>
                </div>
              </div>
            {/each}
          </div>
          {#if Object.keys(errors).length}
            <div class="mt-2 text-[11px] text-[var(--red)]">{Object.keys(errors).length} 项校验未通过，不能保存。</div>
          {/if}
        </div>
        <div class="flex items-center gap-2 px-4 py-3 border-t border-[var(--line)] sticky bottom-0 bg-[var(--panel)]">
          <button class="text-[12px] px-3 py-1.5 rounded-md border border-[var(--line)] text-[var(--dim)]" onclick={() => (reviewOpen = false)}>取消</button>
          <div class="flex-1"></div>
          <button class="text-[12px] px-2.5 py-1.5 rounded-md border border-[var(--line)] text-[var(--dim)]" onclick={discard}>放弃全部改动</button>
          <button class="text-[12px] px-3 py-1.5 rounded-md bg-[var(--green)] text-[#0b2a1a] font-medium disabled:opacity-50"
            disabled={saving || Object.keys(errors).length > 0}
            onclick={save}>{saving ? '保存中…' : '确认保存'}</button>
        </div>
      </div>
    </div>
  {/if}
</div>
