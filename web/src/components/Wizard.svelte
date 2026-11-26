<script lang="ts">
  /**
   * 首次运行向导（UI-SPEC §5）：① 选模拟器 → ② 起个名 → ③ 选方案 → 开始
   *
   * 三条硬要求：
   * - 右上角**始终**有「跳过」——不把人困在流程里
   * - 第 1 步探测失败要能手动填 ADB，**不进死路**
   * - 第 3 步右侧实时显示预计耗时，这是选方案的唯一决策依据
   */
  import { API_BASE } from '../lib/commands';

  let {
    ondone,
    onskip,
    canCreate = true,
    createReason = '',
  }: {
    ondone: (acc: string) => void;
    onskip: () => void;
    /** 当前环境能否真的创建账号（config 目录可写） */
    canCreate?: boolean;
    createReason?: string;
  } = $props();

  const EMUS = [
    { id: 'mumu', name: 'MuMu 12', port: 16384, dd: '网易官方，推荐' },
    { id: 'ld', name: 'LDPlayer 9', port: 5555, dd: '雷电模拟器' },
    { id: 'bluestacks', name: 'BlueStacks 5', port: 5555, dd: '蓝叠' },
    { id: 'manual', name: '手动填 ADB 地址', port: 0, dd: '上面都没有？填 host:port' },
  ];

  const NAMES = ['大天狗', '小号1', '小号2', '小号3', '茨木', '酒吞'];

  interface Routine {
    id: string; name: string; desc: string; tasks: string[];
    estimate_min: number; estimate_source: string;
  }

  let step = $state(1);
  let emu = $state<string | null>(null);
  let adb = $state('');
  let name = $state('');
  let routine = $state<string | null>(null);
  let routines = $state<Routine[]>([]);
  let creating = $state(false);
  let err = $state<string | null>(null);
  let done = $state<string | null>(null);

  const chosenEmu = $derived(EMUS.find((e) => e.id === emu));
  const chosenRoutine = $derived(routines.find((r) => r.id === routine));

  $effect(() => {
    fetch(`${API_BASE}/api/schema/routines`)
      .then((r) => (r.ok ? r.json() : []))
      .then((d) => { routines = Array.isArray(d) ? d : []; })
      .catch(() => { routines = []; });
  });

  function next() {
    err = null;
    if (step === 2 && !name.trim()) { err = '给这个账号起个名字'; return; }
    step = Math.min(3, step + 1);
  }
  function back() { err = null; step = Math.max(1, step - 1); }

  async function create() {
    if (!emu || !name.trim() || !routine) return;
    creating = true;
    err = null;
    try {
      const serial = adb.trim() || `127.0.0.1:${chosenEmu?.port ?? 5555}`;
      const r = await fetch(`${API_BASE}/api/accounts`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          name: name.trim(),
          emulator: { kind: emu, serial },
          routine,
        }),
      });
      if (!r.ok) {
        const d = await r.json().catch(() => ({}));
        throw new Error(d?.detail?.message ?? `创建失败（HTTP ${r.status}）`);
      }
      const d = await r.json();
      done = d.id ?? name.trim();
    } catch (e: any) {
      // 服务端暂不支持创建时，仍给出明确指引而不是假装成功
      err = String(e?.message ?? e);
    } finally {
      creating = false;
    }
  }

  const fmtMin = (m: number) => (m >= 60 ? `${Math.floor(m / 60)}h${String(m % 60).padStart(2, '0')}m` : `${m} 分钟`);
</script>

<div class="min-h-screen flex items-start justify-center p-6">
  <div class="w-full max-w-[900px] rounded-[var(--r)] border border-[var(--line)] bg-[var(--panel)] p-7 relative">
    <button class="absolute top-4 right-4 text-[12px] px-2.5 py-1 rounded-md border border-[var(--line)] text-[var(--dim)]"
      onclick={onskip}>跳过</button>

    <h1 class="text-[19px] font-semibold mb-1">首次运行向导</h1>
    {#if !canCreate}
      <div class="mb-4 rounded-lg border border-[var(--amber)]/40 bg-[var(--amber)]/10 px-3 py-2 text-[12px] text-[var(--amber)]">
        当前环境不能创建账号：{createReason || '配置目录不可写'}
        <div class="text-[11px] text-[var(--dim2)] mt-1">可以先用 OAS 自己建好配置，再回到这里查看。</div>
      </div>
    {/if}
    <p class="text-[12.5px] text-[var(--dim2)] mb-6">
      {#if done}完成{:else}① 选模拟器 ── ② 起个名 ── ③ 选方案{/if}
    </p>

    <!-- 步骤指示 -->
    <div class="flex items-center gap-2 mb-6">
      {#each [1, 2, 3] as n}
        <div class="flex items-center gap-2">
          <span class="w-6 h-6 rounded-full grid place-items-center text-[11.5px] font-mono
            {step > n ? 'bg-[var(--green)] text-[#0b2a1a]' : step === n ? 'bg-[var(--panel2)] border border-[var(--accent)] text-[var(--text)]' : 'bg-[var(--panel2)] text-[var(--dim2)]'}">
            {step > n ? '✓' : n}
          </span>
          {#if n < 3}<span class="w-8 h-px bg-[var(--line2)]"></span>{/if}
        </div>
      {/each}
    </div>

    {#if done}
      <div class="text-center py-8">
        <div class="text-[15px] mb-2">账号「{done}」已创建</div>
        <p class="text-[12.5px] text-[var(--dim2)] mb-6">之后所有操作都在账号墙。</p>
        <button class="text-[13px] px-4 py-2 rounded-lg bg-[var(--green)] text-[#0b2a1a] font-medium"
          onclick={() => ondone(done!)}>开始在账号墙查看</button>
      </div>
    {:else if step === 1}
      <div class="grid gap-2 sm:grid-cols-2">
        {#each EMUS as e}
          <button class="text-left rounded-lg border p-3 {emu === e.id ? 'border-[var(--accent)] bg-[var(--panel2)]' : 'border-[var(--line)]'}"
            onclick={() => (emu = e.id)}>
            <div class="font-medium text-[13px]">{e.name}</div>
            <div class="text-[11px] text-[var(--dim2)] mt-0.5">{e.dd}</div>
          </button>
        {/each}
      </div>
      {#if emu === 'manual'}
        <input class="mt-3 w-full text-[12.5px] px-3 py-2 rounded-lg bg-[var(--panel2)] border border-[var(--line)] outline-none"
          placeholder="127.0.0.1:16384" bind:value={adb} />
      {/if}
      <div class="mt-5 flex justify-end">
        <button class="text-[13px] px-4 py-2 rounded-lg bg-[var(--panel2)] border border-[var(--line)]"
          disabled={!emu} onclick={next}>下一步</button>
      </div>

    {:else if step === 2}
      <label class="block text-[12px] text-[var(--dim2)] mb-1.5" for="wiz-name">账号名</label>
      <input id="wiz-name" class="w-full text-[13px] px-3 py-2 rounded-lg bg-[var(--panel2)] border border-[var(--line)] outline-none"
        placeholder="例如：大天狗" bind:value={name} />
      <div class="mt-2 flex flex-wrap gap-1.5">
        {#each NAMES as n}
          <button class="text-[11.5px] px-2 py-0.5 rounded border border-[var(--line)] text-[var(--dim)]"
            onclick={() => (name = n)}>{n}</button>
        {/each}
      </div>
      <div class="mt-5 flex justify-between">
        <button class="text-[13px] px-4 py-2 rounded-lg border border-[var(--line)] text-[var(--dim)]" onclick={back}>上一步</button>
        <button class="text-[13px] px-4 py-2 rounded-lg bg-[var(--panel2)] border border-[var(--line)]" onclick={next}>下一步</button>
      </div>

    {:else}
      <div class="grid gap-4 md:grid-cols-[1fr_260px]">
        <div class="grid gap-2">
          {#each routines as r}
            <button class="text-left rounded-lg border p-3 {routine === r.id ? 'border-[var(--accent)] bg-[var(--panel2)]' : 'border-[var(--line)]'}"
              onclick={() => (routine = r.id)}>
              <div class="flex items-center gap-2">
                <span class="font-medium text-[13px]">{r.name}</span>
                <span class="text-[10.5px] font-mono text-[var(--dim2)]">{fmtMin(r.estimate_min)}</span>
              </div>
              <div class="text-[11.5px] text-[var(--dim2)] mt-1">{r.desc}</div>
            </button>
          {/each}
          {#if !routines.length}
            <div class="text-[12.5px] text-[var(--dim2)]">读取方案失败，可直接点「下一步」跳过选择。</div>
          {/if}
        </div>

        <aside class="rounded-lg border border-[var(--line)] p-3">
          <div class="text-[12px] text-[var(--dim2)] mb-2">预计耗时与任务</div>
          {#if chosenRoutine}
            <div class="text-[18px] font-semibold mb-1">{fmtMin(chosenRoutine.estimate_min)}</div>
            <div class="text-[10.5px] text-[var(--dim2)] mb-2">
              {chosenRoutine.estimate_source === 'history' ? '（来自历史运行统计）' : '（估算值）'}
            </div>
            <div class="space-y-1">
              {#each chosenRoutine.tasks as t}
                <div class="text-[11.5px] text-[var(--dim)]">· {t}</div>
              {/each}
            </div>
          {:else}
            <div class="text-[11.5px] text-[var(--dim2)]">选一个方案看详情</div>
          {/if}
        </aside>
      </div>
      <div class="mt-5 flex justify-between">
        <button class="text-[13px] px-4 py-2 rounded-lg border border-[var(--line)] text-[var(--dim)]" onclick={back}>上一步</button>
        {#if canCreate}
          <button class="text-[13px] px-4 py-2 rounded-lg bg-[var(--green)] text-[#0b2a1a] font-medium"
            disabled={creating} onclick={create}>{creating ? '创建中…' : '开始'}</button>
        {:else}
          <button class="text-[13px] px-4 py-2 rounded-lg border border-[var(--line)] text-[var(--dim2)]"
            onclick={onskip}>去账号墙</button>
        {/if}
      </div>
    {/if}

    {#if err}
      <div class="mt-3 text-[12px] text-[var(--red)]">{err}</div>
    {/if}
  </div>
</div>
