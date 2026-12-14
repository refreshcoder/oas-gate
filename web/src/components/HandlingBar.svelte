<script lang="ts">
  import { Activity } from '@lucide/svelte';
  import type { Handling } from '../lib/types';

  let { handling, compact = false }: { handling?: Handling | null; compact?: boolean } = $props();

  const STAGE: Record<string, string> = {
    detected: '检测到错误',
    repairing: '正在自动修复',
    verifying: '观察是否恢复',
    ai_deciding: 'AI 判定中',
    ai_repairing: 'AI 修复中',
    ai_verifying: 'AI 修复后观察',
  };

  const label = $derived(handling?.stage ? (STAGE[handling.stage] || handling.stage) : '处理中');
  const source = $derived(handling?.source === 'ai' ? 'AI' : '自动处理');
  const pct = $derived(Math.round(Math.max(0, Math.min(1, Number(handling?.progress || 0))) * 100));
</script>

{#if handling?.active}
  <div class="rounded-lg border border-[var(--amber)]/40 bg-[var(--amber)]/8 px-2.5 py-2" role="status" aria-live="polite">
    <div class="flex items-center gap-1.5 text-[11px] text-[var(--amber)]">
      <Activity size={12} class="animate-pulse" />
      <span class="font-medium">{source} · {label}</span>
      {#if !compact}<span class="text-[var(--dim2)] truncate">{handling.detail || ''}</span>{/if}
      <span class="ml-auto font-mono text-[10px]">{pct}%</span>
    </div>
    <div class="mt-1 h-1.5 rounded bg-[var(--panel2)] overflow-hidden" role="progressbar"
      aria-valuenow={pct} aria-valuemin="0" aria-valuemax="100">
      <div class="h-full bg-[var(--amber)] transition-all duration-500" style="width:{Math.max(5, pct)}%"></div>
    </div>
  </div>
{/if}
