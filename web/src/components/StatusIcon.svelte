<script lang="ts">
  /**
   * 状态图标（UI-SPEC 状态系统）。
   *
   * 文本只保留 2 字短词（运行/排队/准备/等待/冷却/空闲/待处理），
   * 密集位置（墙卡 chip、侧栏、时间轴行首）只显示图标 + title/aria。
   */
  import { DISPLAY_TEXT, type DisplayState } from '../lib/types';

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
  <svg
    width={size} height={size} viewBox="0 0 16 16" fill="none"
    stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"
    aria-hidden="true"
  >
    {#if state === 'RUNNING'}
      <path d="M5 3.2v9.6L13 8 5 3.2Z" fill="currentColor" stroke="none" />
    {:else if state === 'QUEUED'}
      <path d="M3 5h10M3 8h10M3 11h7" />
    {:else if state === 'PREPARING'}
      <circle cx="8" cy="8" r="5.2" stroke-dasharray="3 2.4" />
    {:else if state === 'STANDBY'}
      <circle cx="8" cy="8" r="5.2" />
      <path d="M8 5v3.2l2 1.4" />
    {:else if state === 'WAITING'}
      <circle cx="8" cy="8" r="5.2" />
      <path d="M8 5v3.2l2 1.4" />
    {:else if state === 'COOLDOWN'}
      <path d="M8 2v12M2.8 5l10.4 6M13.2 5 2.8 11" />
    {:else if state === 'IDLE'}
      <circle cx="8" cy="8" r="4.6" />
    {:else if state === 'NEEDS_HUMAN'}
      <path d="M8 2.2 14 13H2L8 2.2Z" />
      <path d="M8 6.2v3.2" />
      <circle cx="8" cy="11.4" r="0.9" fill="currentColor" stroke="none" />
    {/if}
  </svg>
  {#if withText}<span class="text-[11.5px] leading-none">{DISPLAY_TEXT[state]}</span>{/if}
</span>
