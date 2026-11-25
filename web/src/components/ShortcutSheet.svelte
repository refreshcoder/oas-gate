<script lang="ts">
  /** 快捷键表（UI-SPEC §2.4），`?` 唤出 */
  import { modKey } from '../lib/keys';

  let { onclose }: { onclose: () => void } = $props();

  const rows: { keys: string[]; desc: string; note?: string }[] = [
    { keys: [`${modKey()}K`, '/'], desc: '命令面板', note: '唯一万能入口' },
    { keys: ['1', '–', '5'], desc: '切换工作台标签', note: '概览/时间轴/日志/配置/历史' },
    { keys: ['g', 'w'], desc: '回账号墙', note: '依次按下' },
    { keys: ['s'], desc: '启动 / 暂停当前账号', note: '仅在非输入态生效' },
    { keys: ['f'], desc: '切换日志跟随' },
    { keys: ['e'], desc: '只看出错' },
    { keys: [`${modKey()}F`], desc: '聚焦搜索框' },
    { keys: ['Esc'], desc: '关闭浮层 / 退一层' },
    { keys: ['?'], desc: '本快捷键表' },
  ];
</script>

<div class="fixed inset-0 z-[60] flex items-center justify-center bg-black/50" role="presentation"
  onclick={onclose}
  onkeydown={(e) => { if (e.key === 'Escape') onclose(); }}
>
  <div
    class="w-[min(560px,92vw)] rounded-[var(--r)] border border-[var(--line2)] bg-[var(--panel)] p-5 shadow-2xl"
    role="dialog"
    aria-label="快捷键"
    tabindex="-1"
    onclick={(e) => e.stopPropagation()}
    onkeydown={(e) => e.stopPropagation()}
  >
    <div class="flex items-center mb-3">
      <span class="text-[14px] font-semibold">快捷键</span>
      <div class="flex-1"></div>
      <button class="text-[var(--dim)] hover:text-[var(--text)]" onclick={onclose} aria-label="关闭">✕</button>
    </div>
    <div class="space-y-1.5">
      {#each rows as r}
        <div class="flex items-center gap-3 text-[12.5px]">
          <span class="flex gap-1 w-[110px] shrink-0">
            {#each r.keys as k}
              {#if k === '–'}<span class="text-[var(--dim2)]">–</span>
              {:else}<kbd class="kbd">{k}</kbd>{/if}
            {/each}
          </span>
          <span class="flex-1">{r.desc}</span>
          {#if r.note}<span class="text-[10.5px] text-[var(--dim2)]">{r.note}</span>{/if}
        </div>
      {/each}
    </div>
    <div class="mt-4 text-[11px] text-[var(--dim2)]">
      原则：单键不抢输入焦点（输入框内一律不触发），且都有鼠标等价路径 —— 键盘是加速器不是门槛。
    </div>
  </div>
</div>
