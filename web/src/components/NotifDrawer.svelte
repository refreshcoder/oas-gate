<script lang="ts">
  /**
   * 通知中心（UI-SPEC §2.2）
   *
   * - 右侧抽屉，非弹窗
   * - 只装「需要你决策的事」，不装进度
   * - 已读/未读只用小圆点，不整行变色
   * - 一条最多 3 个动作，第一个是推荐动作（绿底）
   */
  import type { Notification } from '../lib/notifications';
  import { unreadCount } from '../lib/notifications';

  let {
    items,
    onclose,
    onact,
    onreadall,
    onopen,
  }: {
    items: Notification[];
    onclose: () => void;
    onact: (n: Notification, actionId: string) => void;
    onreadall: () => void;
    onopen: (n: Notification) => void;
  } = $props();

  const unread = $derived(unreadCount(items));
</script>

<div class="fixed inset-0 z-[55] bg-black/40" role="presentation" onclick={onclose}></div>

<div
  class="fixed top-0 right-0 bottom-0 z-[56] w-[min(400px,94vw)] bg-[var(--panel)] border-l border-[var(--line2)] flex flex-col shadow-2xl"
  role="dialog"
  aria-label="通知"
  tabindex="-1"
>
  <header class="flex items-center gap-2 px-4 h-[52px] border-b border-[var(--line)]">
    <span class="text-[13.5px] font-semibold">通知</span>
    {#if unread}<span class="text-[11px] px-1.5 py-0.5 rounded-full bg-[var(--red)] text-[#2a0b0b] font-mono">{unread}</span>{/if}
    <div class="flex-1"></div>
    {#if items.length}
      <button class="text-[11.5px] text-[var(--dim)] hover:text-[var(--text)]" onclick={onreadall}>全部标记已读</button>
    {/if}
    <button class="text-[var(--dim)] hover:text-[var(--text)] px-1" onclick={onclose} aria-label="关闭通知">✕</button>
  </header>

  <div class="flex-1 overflow-y-auto">
    {#if items.length === 0}
      <div class="p-6 text-center text-[12.5px] text-[var(--dim2)]">
        没有需要你处理的事
        <div class="mt-1 text-[11px]">进度在账号卡片上，事件在日志里</div>
      </div>
    {/if}

    {#each items as n (n.id)}
      <div class="px-4 py-3 border-b border-[var(--line)]">
        <div class="flex items-start gap-2">
          <span
            class="mt-[6px] w-1.5 h-1.5 rounded-full shrink-0 {n.read ? 'bg-[var(--dim2)]' : 'bg-[var(--red)]'}"
            aria-label={n.read ? '已读' : '未读'}
          ></span>
          <div class="flex-1 min-w-0">
            <div class="flex items-baseline gap-2">
              <button class="text-[13px] text-left hover:underline truncate" onclick={() => onopen(n)}>
                {n.title}
              </button>
              {#if n.count > 1}
                <span class="text-[10.5px] font-mono text-[var(--amber)] shrink-0">×{n.count}</span>
              {/if}
              <div class="flex-1"></div>
              <span class="text-[10.5px] text-[var(--dim2)] font-mono shrink-0">{n.when}</span>
            </div>
            {#if n.body}
              <div class="text-[11.5px] text-[var(--dim)] mt-0.5 break-words">{n.body}</div>
            {/if}
            {#if n.actions.length}
              <div class="flex flex-wrap gap-1.5 mt-2">
                {#each n.actions.slice(0, 3) as act}
                  <button
                    class="text-[11.5px] px-2 py-0.5 rounded-md disabled:opacity-50
                      {act.primary
                        ? 'bg-[var(--green)] text-[#0b2a1a] font-medium'
                        : 'bg-[var(--panel2)] border border-[var(--line)] text-[var(--dim)]'}"
                    onclick={() => onact(n, act.id)}
                  >{act.label}</button>
                {/each}
              </div>
            {/if}
          </div>
        </div>
      </div>
    {/each}
  </div>
</div>
