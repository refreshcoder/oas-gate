<script lang="ts">
  /** AI 托管设置（此前只能改环境变量、面板里没有任何入口）。 */
  import { API_BASE } from '../lib/commands';
  import type { AiStatus } from '../lib/types';

  let { onclose, onchange }: { onclose: () => void; onchange?: () => void } = $props();

  let st = $state<AiStatus | null>(null);
  let err = $state('');
  let msg = $state('');
  let saving = $state(false);
  let keyInput = $state('');
  let mode = $state<'report' | 'auto'>('report');
  let model = $state('deepseek-chat');
  let baseUrl = $state('https://api.deepseek.com');
  let limit = $state(20);
  let autoLearn = $state(true);

  async function load() {
    err = '';
    try {
      const r = await fetch(`${API_BASE}/api/ai`);
      if (!r.ok) {
        const j = await r.json().catch(() => ({}));
        const d = j?.detail;
        throw new Error(typeof d === 'string' ? d : (d?.message || `HTTP ${r.status}`));
      }
      st = await r.json();
      mode = st!.mode;
      model = st!.model;
      baseUrl = st!.base_url;
      limit = st!.daily_limit;
      autoLearn = st!.auto_learn !== false;
    } catch (e: any) {
      err = String(e?.message ?? e);
    }
  }

  $effect(() => {
    void load();
  });

  async function save() {
    saving = true;
    err = '';
    msg = '';
    try {
      const body: Record<string, unknown> = {
        mode, model, base_url: baseUrl, daily_limit: Number(limit), auto_learn: autoLearn,
      };
      if (keyInput.trim()) body.api_key = keyInput.trim();
      const r = await fetch(`${API_BASE}/api/ai`, {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(body),
      });
      const j = await r.json().catch(() => ({}));
      if (!r.ok) {
        const d = j?.detail;
        err = typeof d === 'string' ? d : (d?.message || `HTTP ${r.status}`);
        return;
      }
      keyInput = '';
      msg = '已保存，立即生效';
      await load();
      onchange?.();
    } catch (e: any) {
      err = String(e?.message ?? e);
    } finally {
      saving = false;
    }
  }

  async function clearKey() {
    err = '';
    msg = '';
    try {
      const r = await fetch(`${API_BASE}/api/ai`, {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ api_key: '' }),
      });
      if (!r.ok) {
        const j = await r.json().catch(() => ({}));
        const d = j?.detail;
        throw new Error(typeof d === 'string' ? d : (d?.message || `HTTP ${r.status}`));
      }
      await load();
      msg = '已清除 API Key，AI 托管关闭';
      onchange?.();
    } catch (e: any) {
      err = String(e?.message ?? e);
    }
  }

  const statusText = $derived(
    st?.enabled ? (st.mode === 'auto' ? '自动执行' : '仅建议') : '未启用',
  );
</script>

<div
  class="fixed inset-0 z-[60] flex items-center justify-center bg-black/50 p-4"
  role="presentation"
  onclick={onclose}
  onkeydown={(e) => { if (e.key === 'Escape') onclose(); }}
>
  <div
    class="w-[min(640px,94vw)] max-h-[88vh] overflow-y-auto rounded-[var(--r)] border border-[var(--line2)] bg-[var(--panel)] p-5 shadow-2xl"
    role="dialog"
    aria-label="AI 托管"
    tabindex="-1"
    onclick={(e) => e.stopPropagation()}
    onkeydown={(e) => e.stopPropagation()}
  >
    <div class="flex items-center gap-2 mb-1">
      <span class="text-[14px] font-semibold">AI 托管</span>
      <span class="text-[10.5px] px-1.5 py-0.5 rounded {st?.enabled ? 'bg-[var(--violet)]/20 text-[var(--violet)]' : 'bg-[var(--panel2)] text-[var(--dim2)]'}">
        {statusText}
      </span>
      <div class="flex-1"></div>
      <button class="text-[var(--dim)] hover:text-[var(--text)]" onclick={onclose} aria-label="关闭">✕</button>
    </div>
    <div class="text-[11.5px] text-[var(--dim2)] mb-4">
      OAS 自动修复失败后（同一原因 10 分钟内 ≥2 次），由模型基于整个 OASGate 的上下文给出判断；
      失败一律退回人工。默认「仅建议」，不会替你点。
    </div>

    {#if err}
      <div class="mb-3 text-[12px] text-[var(--red)] border border-[var(--red)]/40 rounded-md px-3 py-2">{err}</div>
    {/if}
    {#if msg}
      <div class="mb-3 text-[12px] text-[var(--green)] border border-[var(--green)]/40 rounded-md px-3 py-2">{msg}</div>
    {/if}

    {#if st}
      <div class="space-y-3">
        <div class="rounded-[var(--r)] border border-[var(--line)] p-3">
          <div class="flex items-center gap-2 mb-1.5">
            <span class="text-[12.5px]">API Key</span>
            {#if st.key_set}
              <span class="text-[10.5px] font-mono text-[var(--dim2)]">已设置 {st.key_hint}</span>
              <button class="text-[10.5px] px-1.5 py-0.5 rounded border border-[var(--line)] text-[var(--dim)]" onclick={clearKey}>清除</button>
            {:else}
              <span class="text-[10.5px] text-[var(--amber)]">未设置 —— 不填就不会触发任何 AI 调用</span>
            {/if}
          </div>
          <input
            type="password"
            class="w-full bg-[var(--panel2)] border border-[var(--line)] rounded-md px-2 py-1.5 text-[12.5px] font-mono"
            placeholder={st.key_set ? '留空则保持不变；输入新值可替换' : 'sk-...（DeepSeek / 兼容 OpenAI 的端点）'}
            bind:value={keyInput}
            autocomplete="off"
          />
          <div class="text-[10.5px] text-[var(--dim2)] mt-1">
            只保存在本机 `gateway/ai-settings.json`（0600，已 gitignore）；接口只返回掩码，不回传明文。
          </div>
        </div>

        <div class="rounded-[var(--r)] border border-[var(--line)] p-3">
          <div class="text-[12.5px] mb-1.5">模式</div>
          <div class="flex gap-2">
            <button
              class="text-[12px] px-3 py-1 rounded-md border {mode === 'report' ? 'border-[var(--violet)] text-[var(--violet)] bg-[var(--violet)]/10' : 'border-[var(--line)] text-[var(--dim)]'}"
              onclick={() => (mode = 'report')}
            >仅建议</button>
            <button
              class="text-[12px] px-3 py-1 rounded-md border {mode === 'auto' ? 'border-[var(--violet)] text-[var(--violet)] bg-[var(--violet)]/10' : 'border-[var(--line)] text-[var(--dim)]'}"
              onclick={() => (mode = 'auto')}
            >自动执行</button>
          </div>
          {#if mode === 'auto'}
            <div class="text-[10.5px] text-[var(--amber)] mt-1.5">
              自动执行会真的调用「重连 / 重启游戏」等动作（与人工点击同一条路径，受额度与冷却限制）。
            </div>
          {/if}

          <label class="flex items-start gap-2 mt-3 cursor-pointer select-none">
            <input type="checkbox" bind:checked={autoLearn} class="mt-0.5 accent-[var(--violet)]" />
            <span class="text-[12px] leading-[17px]">
              未知界面自动学习模板
              <span class="block text-[10.5px] text-[var(--dim2)]">
                同一错误码 10 分钟内第 2 次时，先让 AI 从截图框出安全关闭按钮、裁剪成 OAS 模板；
                学不会才走 AI 决策。关闭后仍可在问题卡手动「学习此弹窗」。
              </span>
            </span>
          </label>
        </div>

        <div class="grid grid-cols-1 sm:grid-cols-2 gap-3">
          <label class="rounded-[var(--r)] border border-[var(--line)] p-3 block">
            <div class="text-[12px] mb-1.5">模型</div>
            <input class="w-full bg-[var(--panel2)] border border-[var(--line)] rounded-md px-2 py-1.5 text-[12.5px] font-mono" bind:value={model} />
          </label>
          <label class="rounded-[var(--r)] border border-[var(--line)] p-3 block">
            <div class="text-[12px] mb-1.5">每日额度（全局）</div>
            <input type="number" min="1" max="500" class="w-full bg-[var(--panel2)] border border-[var(--line)] rounded-md px-2 py-1.5 text-[12.5px] font-mono" bind:value={limit} />
          </label>
        </div>

        <label class="rounded-[var(--r)] border border-[var(--line)] p-3 block">
          <div class="text-[12px] mb-1.5">接口地址</div>
          <input class="w-full bg-[var(--panel2)] border border-[var(--line)] rounded-md px-2 py-1.5 text-[12.5px] font-mono" bind:value={baseUrl} />
        </label>

        {#if st.accounts.length || st.ignored_accounts}
          <div class="rounded-[var(--r)] border border-[var(--line)] p-3">
            <div class="text-[12px] mb-2">今日额度（OASGate 全局，跨天自动重置）</div>
            {#if st.ignored_accounts}
              <div class="text-[10.5px] text-[var(--dim2)] mb-1.5">
                未启动 {st.ignored_accounts} 个账号不参与触发，但 AI 仍可读取全局上下文；额度为 OASGate 共享。
              </div>
            {/if}
            {#each st.accounts as a}
              <div class="flex items-center gap-2 text-[12px] py-1">
                <span class="w-[120px] shrink-0 truncate">{a.id}</span>
                <div class="flex-1 h-1.5 rounded bg-[var(--panel2)] overflow-hidden">
                  <div class="h-full bg-[var(--violet)]" style="width:{st!.daily_limit ? Math.min(100, (a.used / st!.daily_limit) * 100) : 0}%"></div>
                </div>
                <span class="w-[86px] shrink-0 text-right font-mono text-[11px] text-[var(--dim2)]">{a.used}/{st!.daily_limit}</span>
              </div>
            {/each}
          </div>
        {/if}

        <div class="text-[10.5px] text-[var(--dim2)]">
          触发条件：同一错误原因在 {st.trigger.window_s / 60} 分钟内出现 ≥{st.trigger.threshold} 次；
          同一错误码两次 AI 判定至少间隔 {st.trigger.cooldown_s / 60} 分钟。
        </div>
      </div>
    {/if}

    <div class="flex items-center gap-2 mt-4">
      <button
        class="text-[12.5px] px-3 py-1.5 rounded-lg bg-[var(--violet)] text-white font-medium disabled:opacity-50"
        disabled={saving}
        onclick={save}
      >{saving ? '保存中…' : '保存'}</button>
      <button class="text-[12.5px] px-3 py-1.5 rounded-lg border border-[var(--line)] text-[var(--dim)]" onclick={onclose}>关闭</button>
      <div class="flex-1"></div>
      <span class="text-[10.5px] text-[var(--dim2)]">保存后立即生效，无需重启 gateway</span>
    </div>
  </div>
</div>
