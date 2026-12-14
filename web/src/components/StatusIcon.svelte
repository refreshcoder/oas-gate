<script lang="ts">
  /**
   * 状态图标（UI-SPEC 状态系统）。
   *
   * 文本只保留 2 字短词（运行/排队/准备/等待/冷却/空闲/待处理），
   * 密集位置（墙卡 chip、侧栏、时间轴行首）只显示图标 + title/aria。
   */
  import { DISPLAY_TEXT, type DisplayState } from '../lib/types';
  import { AlertTriangle, Circle, Clock3, ListOrdered, LoaderCircle, Play, Timer } from '@lucide/svelte';

  let {
    state,
    size = 12,
    withText = false,
  }: { state: DisplayState; size?: number; withText?: boolean } = $props();

  const color: Record<DisplayState, string> = {
    RUNNING: 'text-[var(--green)]',
    QUEUED: 'text-[var(--amber)]',
    PREPARING: 'text-[var(--amber)]',
    WAITING: 'text-[var(--dim)]',
    COOLDOWN: 'text-[var(--dim2)]',
    IDLE: 'text-[var(--dim2)]',
    NEEDS_HUMAN: 'text-[var(--red)]',
    STANDBY: 'text-[var(--dim2)]',
  };
</script>

<span
  class="inline-flex items-center gap-1 align-middle {color[state]}"
  title={DISPLAY_TEXT[state]}
  aria-label={DISPLAY_TEXT[state]}
  role="img"
>
  {#if state === 'RUNNING'}
    <Play {size} fill="currentColor" strokeWidth={1.5} />
  {:else if state === 'QUEUED'}
    <ListOrdered {size} strokeWidth={1.8} />
  {:else if state === 'PREPARING'}
    <LoaderCircle {size} class="animate-spin" strokeWidth={1.8} />
  {:else if state === 'STANDBY'}
    <Clock3 {size} strokeWidth={1.8} />
  {:else if state === 'WAITING'}
    <Clock3 {size} strokeWidth={1.8} />
  {:else if state === 'COOLDOWN'}
    <Timer {size} strokeWidth={1.8} />
  {:else if state === 'IDLE'}
    <Circle {size} strokeWidth={1.8} />
  {:else if state === 'NEEDS_HUMAN'}
    <AlertTriangle {size} strokeWidth={1.8} />
  {/if}
  {#if withText}<span class="text-[11.5px] leading-none">{DISPLAY_TEXT[state]}</span>{/if}
</span>
