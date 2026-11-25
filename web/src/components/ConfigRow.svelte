<script lang="ts">
  /** 单行配置控件：5 种 widget + 依赖置灰 + 就地校验（UI-SPEC §4.5） */
  import type { SchemaItem } from '../lib/form';

  let {
    item,
    value,
    error = null,
    disabled = false,
    onchange,
  }: {
    item: SchemaItem;
    value: unknown;
    error?: string | null;
    disabled?: boolean;
    onchange: (v: unknown) => void;
  } = $props();

  const greyed = $derived(disabled || item.disabled);
</script>

<div class="flex items-start gap-3 py-2 border-b border-[var(--line)] last:border-0 min-w-0">
  <div class="flex-1 min-w-0">
    <div class="flex items-center gap-1.5 flex-wrap">
      <span class="text-[12.5px] {greyed ? 'text-[var(--dim2)]' : ''}">{item.label}</span>
      {#if item.requires_restart}
        <span class="text-[10px] px-1 py-0.5 rounded bg-[var(--amber)]/20 text-[var(--amber)]">需重启</span>
      {/if}
      <span class="text-[10px] font-mono text-[var(--dim2)] truncate">{item.key}</span>
    </div>
    {#if item.help}
      <div class="text-[11px] text-[var(--dim2)] mt-0.5">{item.help}</div>
    {/if}
    {#if error}
      <div class="text-[11px] text-[var(--red)] mt-0.5">{error}</div>
    {/if}
  </div>

  <div class="w-[46%] sm:w-[180px] shrink-0 {greyed ? 'opacity-45' : ''}">
    {#if item.type === 'switch'}
      <button
        class="relative w-9 h-5 rounded-full transition-colors {value ? 'bg-[var(--green)]' : 'bg-[var(--panel2)] border border-[var(--line2)]'}"
        role="switch"
        aria-checked={!!value}
        aria-label={item.label}
        disabled={greyed}
        onclick={() => onchange(!value)}
      >
        <span class="absolute top-0.5 left-0.5 w-4 h-4 rounded-full bg-white transition-transform {value ? 'translate-x-4' : ''}"></span>
      </button>
    {:else if item.type === 'select'}
      <select
        class="w-full text-[12.5px] px-2 py-1 rounded-md bg-[var(--panel2)] border border-[var(--line)] outline-none focus:border-[var(--blue)] {error ? 'border-[var(--red)]' : ''}"
        value={String(value ?? '')}
        disabled={greyed}
        aria-label={item.label}
        onchange={(e) => onchange((e.currentTarget as HTMLSelectElement).value)}
      >
        {#each item.options ?? [] as o}
          <option value={String(o.value)}>{o.label}</option>
        {/each}
      </select>
    {:else if item.type === 'number'}
      <div class="flex items-center gap-1">
        <input
          type="number"
          class="w-full text-[12.5px] px-2 py-1 rounded-md bg-[var(--panel2)] border border-[var(--line)] outline-none focus:border-[var(--blue)] {error ? 'border-[var(--red)]' : ''}"
          value={value ?? ''}
          disabled={greyed}
          aria-label={item.label}
          oninput={(e) => {
            const raw = (e.currentTarget as HTMLInputElement).value;
            onchange(raw === '' ? '' : Number(raw));
          }}
        />
        {#if item.unit}<span class="text-[11px] text-[var(--dim2)] shrink-0">{item.unit}</span>{/if}
      </div>
    {:else}
      <input
        type="text"
        class="w-full text-[12.5px] px-2 py-1 rounded-md bg-[var(--panel2)] border border-[var(--line)] outline-none focus:border-[var(--blue)] font-mono {error ? 'border-[var(--red)]' : ''}"
        value={String(value ?? '')}
        placeholder={item.type === 'time' ? 'YYYY-MM-DD HH:MM:SS' : ''}
        disabled={greyed}
        aria-label={item.label}
        oninput={(e) => onchange((e.currentTarget as HTMLInputElement).value)}
      />
    {/if}
  </div>
</div>
