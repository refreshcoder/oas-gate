<script lang="ts">
  /**
   * 截图查看器（对应契约 `GET /accounts/{id}/screenshot`）
   *
   * 为什么单独做：处方动作里的 `view_screenshot` 是「查看证据」而不是「执行动作」，
   * 它不该走 POST /actions（gateway 会回"这是查看证据的动作，不需要执行"），
   * 而应该直接打开这个查看器。
   *
   * 截图不缓存（`Cache-Control: no-store`）：OAS 的 log/error 目录会被清理。
   */
  import { API_BASE } from '../lib/commands';

  let {
    aid,
    span = null,
    onclose,
  }: { aid: string; span?: string | null; onclose: () => void } = $props();

  interface Item { index: number; name: string }
  let items = $state<Item[]>([]);
  let current = $state(0);
  let loading = $state(true);
  let err = $state<string | null>(null);
  let resolved = $state<boolean | null>(null);

  const src = $derived(
    `${API_BASE}/api/accounts/${encodeURIComponent(aid)}/screenshot?index=${current}` +
      (span ? `&span=${encodeURIComponent(span)}` : ''),
  );

  async function load() {
    loading = true;
    err = null;
    try {
      const q = span ? `?span=${encodeURIComponent(span)}` : '';
      const r = await fetch(`${API_BASE}/api/accounts/${encodeURIComponent(aid)}/screenshots${q}`);
      if (!r.ok) {
        const d = await r.json().catch(() => ({}));
        throw new Error(d?.detail?.message ?? `HTTP ${r.status}`);
      }
      const d = await r.json();
      resolved = d.resolved;
      items = d.items ?? [];
      current = Math.max(0, items.length - 1);   // 默认看最后一张（出错那一刻）
      if (!d.count) err = '这个账号还没有错误截图';
      else if (d.resolved === false) err = '截图目录没有映射到本地（容器路径问题）';
    } catch (e: any) {
      err = String(e?.message ?? e);
    } finally {
      loading = false;
    }
  }

  $effect(() => {
    if (aid) load();
  });

  function step(delta: number) {
    if (!items.length) return;
    current = (current + delta + items.length) % items.length;
  }

  function onkey(e: KeyboardEvent) {
    if (e.key === 'Escape') { e.preventDefault(); onclose(); }
    else if (e.key === 'ArrowLeft') { e.preventDefault(); step(-1); }
    else if (e.key === 'ArrowRight') { e.preventDefault(); step(1); }
  }
</script>

<svelte:window onkeydown={onkey} />

<div
  class="fixed inset-0 z-[60] flex flex-col bg-[#05070c]/97 backdrop-blur-sm"
  role="dialog"
  aria-label="错误截图"
  tabindex="-1"
  onclick={(e) => { if (e.target === e.currentTarget) onclose(); }}
  onkeydown={(e) => { if (e.key === 'Escape') onclose(); }}
>
  <header class="flex items-center gap-3 px-4 h-[52px] shrink-0 border-b border-[var(--line2)] bg-[var(--panel)]/60">
    <span class="text-[13px] font-medium">错误截图</span>
    {#if items.length}
      <span class="text-[11.5px] font-mono text-[var(--dim2)]">
        {current + 1} / {items.length}
      </span>
      {#if items[current]}<span class="text-[11px] text-[var(--dim2)] truncate">{items[current].name}</span>{/if}
    {/if}
    <div class="flex-1"></div>
    <button class="text-[12px] px-2.5 py-1 rounded-md border border-[var(--line)] text-[var(--dim)]" onclick={onclose}>
      关闭 <kbd class="kbd ml-1">Esc</kbd>
    </button>
  </header>

  <div class="flex-1 min-h-0 flex items-center justify-center p-4">
    {#if loading}
      <div class="text-[13px] text-[var(--dim2)]">加载中…</div>
    {:else if err}
      <div class="text-center">
        <div class="text-[13px] text-[var(--amber)]">{err}</div>
        <div class="text-[11.5px] text-[var(--dim2)] mt-2 max-w-[420px]">
          OAS 只在报错时保存截图（配置项 <code class="font-mono">Alas.Error.SaveError</code>）。
          如果刚报错却没有目录，检查 OAS 是否开启该配置，以及容器路径映射。
        </div>
      </div>
    {:else if items.length}
      <img
        src={src}
        alt="错误截图 {current + 1}"
        class="max-h-full max-w-full object-contain rounded-lg border border-[var(--line2)] shadow-2xl"
        onerror={() => (err = '图片加载失败')}
      />
    {/if}
  </div>

  {#if items.length > 1}
    <footer class="flex items-center justify-center gap-3 pb-4 shrink-0">
      <button class="text-[12px] px-3 py-1.5 rounded-md border border-[var(--line2)] text-[var(--dim)]"
        onclick={() => step(-1)}>← 上一张</button>
      <span class="text-[11px] text-[var(--dim2)]">用 ← → 翻页</span>
      <button class="text-[12px] px-3 py-1.5 rounded-md border border-[var(--line2)] text-[var(--dim)]"
        onclick={() => step(1)}>下一张 →</button>
    </footer>
  {/if}
</div>
