<script lang="ts">
  /**
   * 调试面板（UI-SPEC §10）：右侧滑出的原始事件流。
   *
   * 只给开发者：正常路径永远不该打开它。所以
   * - 不做进任何菜单，只绑 ⌘⇧D
   * - 不样式美化，等宽字体直接看 seq/type/payload
   */
  let { events, onclose }: { events: any[]; onclose: () => void } = $props();

  let filter = $state('');
  let paused = $state(false);
  let frozen = $state<any[]>([]);

  // 暂停时冻结当前内容，方便对照
  $effect(() => {
    if (paused) frozen = events;
  });
  const shown = $derived(paused ? frozen : events);

  const filtered = $derived(
    filter
      ? shown.filter((e) => JSON.stringify(e).toLowerCase().includes(filter.toLowerCase()))
      : shown,
  );

  function copy() {
    navigator.clipboard?.writeText(JSON.stringify(filtered, null, 1));
  }

  function onkey(e: KeyboardEvent) {
    if (e.key === 'Escape') { e.preventDefault(); onclose(); }
  }
</script>

<svelte:window onkeydown={onkey} />

<aside
  class="fixed right-0 top-0 bottom-0 z-[70] w-[min(560px,92vw)] flex flex-col bg-[var(--bg)] border-l border-[var(--line2)] shadow-2xl"
  aria-label="调试面板"
>
  <header class="flex items-center gap-2 px-3 h-[46px] shrink-0 border-b border-[var(--line)]">
    <span class="text-[12.5px] font-medium">调试 · 原始事件</span>
    <span class="text-[11px] font-mono text-[var(--dim2)]">{filtered.length}/{events.length}</span>
    <div class="flex-1"></div>
    <button class="text-[11.5px] px-2 py-0.5 rounded border border-[var(--line)] {paused ? 'text-[var(--amber)]' : 'text-[var(--dim)]'}"
      onclick={() => (paused = !paused)}>{paused ? '已暂停' : '暂停'}</button>
    <button class="text-[11.5px] px-2 py-0.5 rounded border border-[var(--line)] text-[var(--dim)]" onclick={copy}>复制</button>
    <button class="text-[11.5px] px-2 py-0.5 rounded border border-[var(--line)] text-[var(--dim)]" onclick={onclose}>关闭</button>
  </header>

  <div class="px-3 py-2 shrink-0 border-b border-[var(--line)]">
    <input class="w-full text-[11.5px] font-mono px-2 py-1 rounded bg-[var(--panel2)] border border-[var(--line)] outline-none"
      placeholder="过滤（type / 账号 / 任意字段）…" bind:value={filter} />
  </div>

  <div class="flex-1 min-h-0 overflow-y-auto p-2 space-y-1 font-mono text-[11px]">
    {#if filtered.length === 0}
      <div class="text-[var(--dim2)] text-center py-8">
        {events.length === 0 ? '还没有事件。引擎运行时这里会实时滚动。' : '没有匹配的事件'}
      </div>
    {/if}
    {#each filtered as e, i}
      <div class="rounded border border-[var(--line)] bg-[var(--panel)] p-1.5">
        <div class="flex gap-2 items-center">
          <span class="text-[var(--dim2)]">#{e.seq ?? i}</span>
          <span class="text-[var(--blue)]">{e.type}</span>
          {#if e.acc}<span class="text-[var(--violet)]">{e.acc}</span>{/if}
          <div class="flex-1"></div>
          <span class="text-[var(--dim2)]">{String(e.ts ?? '').slice(11, 19)}</span>
        </div>
        {#if e.data}
          <pre class="mt-1 text-[10.5px] text-[var(--dim)] whitespace-pre-wrap break-all">{JSON.stringify(e.data)}</pre>
        {/if}
      </div>
    {/each}
  </div>
</aside>
