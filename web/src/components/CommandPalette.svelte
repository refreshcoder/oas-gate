<script lang="ts">
  /**
   * 命令面板（UI-SPEC §2.3）
   *
   * - 单一入口，模糊匹配，↑↓ 选择，Enter 执行，Esc 关闭
   * - 命令是动词开头的完整句：「启动 大天狗」而不是「启动」
   * - 关闭后焦点回到原处
   */
  import { splitHighlight, fuzzyScore, modKey } from '../lib/keys';

  export interface Cmd {
    id: string;
    /** 动词开头的完整句，如「启动 大天狗」 */
    label: string;
    group: '动作' | '导航' | '搜索';
    hint?: string;
    run: () => void;
  }

  let {
    commands,
    onclose,
  }: { commands: Cmd[]; onclose: () => void } = $props();

  let q = $state('');
  let sel = $state(0);
  let inputEl: HTMLInputElement | undefined = $state();

  const matched = $derived.by(() => {
    if (!q.trim()) return commands;
    const scored = commands
      .map((c) => ({ c, s: fuzzyScore(q, c.label) }))
      .filter((x) => x.s >= 0)
      .sort((a, b) => b.s - a.s);
    return scored.map((x) => x.c);
  });

  const grouped = $derived.by(() => {
    const order: Cmd['group'][] = ['动作', '导航', '搜索'];
    return order
      .map((g) => ({ group: g, items: matched.filter((c) => c.group === g) }))
      .filter((g) => g.items.length > 0);
  });

  const flat = $derived(grouped.flatMap((g) => g.items));

  // 选中项随结果集变化回到 0
  let lastLen = $state(-1);
  $effect(() => {
    if (flat.length !== lastLen) {
      lastLen = flat.length;
      sel = 0;
    }
  });

  $effect(() => {
    if (inputEl) inputEl.focus();
  });

  function run(i: number) {
    const c = flat[i];
    if (!c) return;
    onclose();
    // 让面板先卸载，再执行（避免执行体改 DOM 时面板还在）
    setTimeout(() => c.run(), 0);
  }

  function onkey(e: KeyboardEvent) {
    if (e.key === 'Escape') {
      e.preventDefault();
      onclose();
    } else if (e.key === 'ArrowDown') {
      e.preventDefault();
      if (flat.length) sel = (sel + 1) % flat.length;
    } else if (e.key === 'ArrowUp') {
      e.preventDefault();
      if (flat.length) sel = (sel - 1 + flat.length) % flat.length;
    } else if (e.key === 'Enter') {
      e.preventDefault();
      run(sel);
    }
  }
</script>

<div
  class="fixed inset-0 z-[60] flex items-start justify-center pt-[12vh] bg-black/50"
  role="presentation"
  onclick={(e) => { if (e.target === e.currentTarget) onclose(); }}
>
  <div
    class="w-[min(640px,92vw)] rounded-[var(--r)] border border-[var(--line2)] bg-[var(--panel)] shadow-2xl overflow-hidden"
    role="dialog"
    aria-label="命令面板"
    tabindex="-1"
  >
    <div class="flex items-center gap-2 px-3 py-2.5 border-b border-[var(--line)]">
      <span class="text-[var(--dim2)] text-[13px]">›</span>
      <input
        bind:this={inputEl}
        bind:value={q}
        onkeydown={onkey}
        class="flex-1 bg-transparent outline-none text-[14px] placeholder:text-[var(--dim2)]"
        placeholder="输入命令或搜索…（例如：启动 大天狗）"
        aria-label="命令输入"
      />
      {#if q.trim()}
        <button class="text-[11px] text-[var(--dim2)] hover:text-[var(--text)]" onclick={() => (q = '')}>清空</button>
      {:else}
        <span class="kbd">{modKey()}K</span>
      {/if}
    </div>

    <div class="max-h-[52vh] overflow-y-auto py-1">
      {#if flat.length === 0}
        <div class="px-3 py-6 text-center text-[12.5px] text-[var(--dim2)]">
          没有匹配的命令
        </div>
      {/if}
      {#each grouped as g}
        <div class="px-3 pt-2 pb-1 text-[10.5px] uppercase tracking-wide text-[var(--dim2)]">{g.group}</div>
        {#each g.items as c}
          {@const i = flat.indexOf(c)}
          <button
            class="w-full text-left px-3 py-1.5 flex items-center gap-2 {i === sel ? 'bg-[var(--panel2)]' : ''}"
            onclick={() => run(i)}
            onmouseenter={() => (sel = i)}
          >
            <span class="text-[13px] flex-1">
              {#each splitHighlight(c.label, q) as part}<span class={part.hit ? 'text-[var(--amber)]' : ''}>{part.text}</span>{/each}
            </span>
            {#if c.hint}<span class="text-[11px] text-[var(--dim2)] font-mono">{c.hint}</span>{/if}
          </button>
        {/each}
      {/each}
    </div>

    <div class="px-3 py-1.5 border-t border-[var(--line)] text-[11px] text-[var(--dim2)] flex gap-3">
      <span>↑↓ 选择</span><span>Enter 执行</span><span>Esc 关闭</span>
    </div>
  </div>
</div>
