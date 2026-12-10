<script lang="ts">
  /**
   * 历史页（UI-SPEC §4.6）
   *
   * 上：近 7 天按任务的成功率（三色条 + 平均耗时）
   * 下：运行记录流水
   *
   * 数据来自真实 task.started / task.finished 事件配对，不是 mock。
   */
  import { API_BASE } from '../lib/commands';

  let { aid, onpublish, task }: { aid: string; onpublish: (m: string) => void; task?: string } = $props();

  interface TaskStat {
    task: string; label?: string; ok: number; fail: number; skip: number; abort: number; unknown?: number;
    total: number; success_rate: number; avg_duration_s: number | null;
  }
  interface DayStat {
    date: string; total: number; ok: number; fail: number;
    skip?: number; abort?: number; unknown?: number;
  }
  interface Run {
    task: string; label?: string; result: string; duration_s: number | null; at: string; why?: string;
  }

  let days = $state(7);
  let stats = $state<{ tasks: TaskStat[]; by_day: DayStat[]; total_runs: number } | null>(null);
  let runs = $state<Run[]>([]);
  let loading = $state(true);
  let err = $state<string | null>(null);
  let resultFilter = $state<'all' | 'ok' | 'fail'>('all');

  /** 时间轴/日志跳过来时只看该任务（raw 或中文名任一匹配） */
  const taskRuns = $derived(task ? runs.filter((r) => r.task === task || r.label === task) : runs);
  const filtered = $derived(
    resultFilter === 'all' ? taskRuns : taskRuns.filter((r) => r.result === resultFilter),
  );
  const shownTasks = $derived(task
    ? (stats?.tasks ?? []).filter((t) => t.task === task || t.label === task)
    : (stats?.tasks ?? []));
  const taskLabel = $derived(shownTasks[0]?.label ?? task ?? '');

  function dur(s: number | null): string {
    if (!s) return '—';
    if (s < 60) return `${s}s`;
    const m = Math.floor(s / 60);
    if (m < 60) return `${m}m${String(s % 60).padStart(2, '0')}s`;
    return `${Math.floor(m / 60)}h${String(m % 60).padStart(2, '0')}m`;
  }

  /** 按天成功率：与后端同口径 ok/(ok+fail)，skip/abort/unknown 不进分母。 */
  function rate(d: DayStat): string {
    const denom = d.ok + d.fail;
    return denom ? `${Math.round((d.ok / denom) * 1000) / 10}%` : '—';
  }

  function when(at: string): string {
    const d = new Date(at);
    if (isNaN(d.getTime())) return at;
    const now = new Date();
    const same = d.toDateString() === now.toDateString();
    const hh = `${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}`;
    return same ? hh : `${d.getMonth() + 1}-${d.getDate()} ${hh}`;
  }

  async function load() {
    loading = true;
    err = null;
    try {
      const [s, r] = await Promise.all([
        fetch(`${API_BASE}/api/accounts/${aid}/stats?days=${days}`),
        fetch(`${API_BASE}/api/accounts/${aid}/runs?days=${days}&limit=200`),
      ]);
      if (!s.ok) throw new Error(`统计接口 ${s.status}`);
      stats = await s.json();
      runs = r.ok ? await r.json() : [];
    } catch (e: any) {
      err = String(e?.message ?? e);
    } finally {
      loading = false;
    }
  }

  $effect(() => {
    if (aid) load();
  });

  /** 导出周报 CSV */
  function exportCsv() {
    const head = '时间,任务,结果,耗时(秒),说明';
    const lines = filtered.map((r) =>
      [when(r.at), r.label ?? r.task, r.result, r.duration_s ?? '', (r.why ?? '').replace(/,/g, '，')].join(','),
    );
    const blob = new Blob(['\ufeff' + [head, ...lines].join('\n')], { type: 'text/csv;charset=utf-8' });
    const a = document.createElement('a');
    a.href = URL.createObjectURL(blob);
    a.download = `${aid}-runs-${days}d.csv`;
    a.click();
    URL.revokeObjectURL(a.href);
    onpublish(`已导出 ${lines.length} 条记录`);
  }
</script>

<div class="space-y-3">
  <div class="rounded-[var(--r)] border border-[var(--line)] bg-[var(--panel)] p-4">
    <div class="flex flex-wrap items-center gap-2 mb-3">
      <div class="text-[13px] font-medium">近 {days} 天</div>
      {#each [7, 14, 30] as d}
        <button
          class="text-[11.5px] px-2 py-0.5 rounded border border-[var(--line)] {days === d ? 'bg-[var(--panel2)] text-[var(--text)]' : 'text-[var(--dim)]'}"
          onclick={() => { days = d; load(); }}
        >{d} 天</button>
      {/each}
      <div class="flex-1"></div>
      {#if task}
        <span class="text-[11.5px] px-2 py-0.5 rounded bg-[var(--violet)]/15 text-[var(--violet)]" title={task}>任务：{taskLabel}</span>
      {/if}
      {#if stats}
        <span class="text-[11.5px] text-[var(--dim2)]">共 <b class="font-mono text-[var(--text)]">{task ? taskRuns.length : stats.total_runs}</b> 次运行</span>
      {/if}
    </div>

    {#if loading}
      <div class="space-y-2">{#each Array(4) as _}<div class="h-7 rounded bg-[var(--panel2)] animate-pulse"></div>{/each}</div>
    {:else if err}
      <div class="text-[12.5px] text-[var(--red)]">读取历史失败：{err}</div>
    {:else if stats && shownTasks.length === 0}
      <div class="text-[12.5px] text-[var(--dim2)]">这段时间还没有运行记录。</div>
    {:else if stats}
      <div class="space-y-1.5">
        {#each shownTasks.slice(0, 12) as t}
          <div class="flex items-center gap-2 text-[12.5px]">
            <span class="w-[150px] shrink-0 truncate" title={t.task}>{t.label ?? t.task}</span>
            <div class="flex-1 min-w-0 h-2.5 rounded-full overflow-hidden bg-[var(--panel2)] flex">
              <div class="bg-[var(--green)]" style="width:{t.total ? (t.ok / t.total) * 100 : 0}%"></div>
              <div class="bg-[var(--red)]" style="width:{t.total ? (t.fail / t.total) * 100 : 0}%"></div>
              <div class="bg-[var(--amber)]" style="width:{t.total ? (t.skip / t.total) * 100 : 0}%"></div>
              <div class="bg-[var(--blue)]" style="width:{t.total ? (t.abort / t.total) * 100 : 0}%"></div>
              <div class="bg-[var(--dim2)]" style="width:{t.total ? ((t.unknown ?? 0) / t.total) * 100 : 0}%"></div>
            </div>
            <span class="w-12 shrink-0 text-right font-mono text-[var(--dim2)]">{Math.round(t.success_rate * 100)}%</span>
            <span class="w-14 shrink-0 text-right font-mono text-[var(--dim2)]">{dur(t.avg_duration_s)}</span>
            <span class="w-10 shrink-0 text-right font-mono text-[var(--dim2)]">×{t.total}</span>
          </div>
        {/each}
      </div>
      <div class="mt-2 flex gap-3 text-[10.5px] text-[var(--dim2)]">
        <span><i class="inline-block w-2 h-2 rounded-sm bg-[var(--green)] mr-1"></i>成功</span>
        <span><i class="inline-block w-2 h-2 rounded-sm bg-[var(--red)] mr-1"></i>失败</span>
        <span><i class="inline-block w-2 h-2 rounded-sm bg-[var(--amber)] mr-1"></i>跳过</span>
        <span><i class="inline-block w-2 h-2 rounded-sm bg-[var(--blue)] mr-1"></i>中止</span>
        <span><i class="inline-block w-2 h-2 rounded-sm bg-[var(--dim2)] mr-1"></i>未知</span>
        <span class="ml-2">右侧：成功率 · 平均耗时 · 次数</span>
      </div>

      <div class="mt-4 pt-3 border-t border-[var(--line)]">
        <div class="flex flex-wrap items-baseline gap-2 mb-2">
          <div class="text-[13px] font-medium">按天</div>
          <span class="text-[10.5px] text-[var(--dim2)]">自然日 00:00 切分 · 成功率 = 成功 /（成功 + 失败）</span>
        </div>
        <div class="space-y-1">
          {#each [...stats.by_day].reverse() as d}
            <div class="flex items-center gap-2 text-[12px]">
              <span class="w-[80px] shrink-0 font-mono text-[11px] text-[var(--dim2)]">{d.date.slice(5)}</span>
              <div class="flex-1 min-w-0 h-2 rounded-full overflow-hidden bg-[var(--panel2)] flex">
                <div class="bg-[var(--green)]" style="width:{d.total ? (d.ok / d.total) * 100 : 0}%"></div>
                <div class="bg-[var(--red)]" style="width:{d.total ? (d.fail / d.total) * 100 : 0}%"></div>
                <div class="bg-[var(--amber)]" style="width:{d.total ? ((d.skip ?? 0) / d.total) * 100 : 0}%"></div>
                <div class="bg-[var(--dim2)]" style="width:{d.total ? ((d.unknown ?? 0) / d.total) * 100 : 0}%"></div>
              </div>
              <span class="w-12 shrink-0 text-right font-mono text-[11px] text-[var(--dim2)]">{d.total} 次</span>
              <span class="w-12 shrink-0 text-right font-mono text-[11px] text-[var(--dim2)]">{rate(d)}</span>
            </div>
          {/each}
        </div>
      </div>
    {/if}
  </div>

  <div class="rounded-[var(--r)] border border-[var(--line)] bg-[var(--panel)] p-4">
    <div class="flex flex-wrap items-center gap-2 mb-2">
      <div class="text-[13px] font-medium">运行记录</div>
      <div class="flex gap-1 ml-1">
        {#each [['all', '全部'], ['ok', '成功'], ['fail', '失败']] as [v, label]}
          <button
            class="text-[11.5px] px-2 py-0.5 rounded border border-[var(--line)] {resultFilter === v ? 'bg-[var(--panel2)] text-[var(--text)]' : 'text-[var(--dim)]'}"
            onclick={() => (resultFilter = v as any)}
          >{label}</button>
        {/each}
      </div>
      <div class="flex-1"></div>
      <button class="text-[11.5px] px-2 py-0.5 rounded border border-[var(--line)] text-[var(--dim)]" onclick={exportCsv}>
        导出周报 CSV
      </button>
    </div>

    {#if loading}
      <div class="space-y-1.5">{#each Array(5) as _}<div class="h-6 rounded bg-[var(--panel2)] animate-pulse"></div>{/each}</div>
    {:else if filtered.length === 0}
      <div class="text-[12.5px] text-[var(--dim2)]">没有符合条件的记录。</div>
    {:else}
      <div>
        {#each filtered as r}
          <div class="flex items-center gap-3 text-[12.5px] py-1 border-b border-[var(--line)] last:border-0">
            <span class="font-mono text-[11px] text-[var(--dim2)] w-[74px] shrink-0">{when(r.at)}</span>
            <span class="flex-1 min-w-0 truncate" title={r.task}>{r.label ?? r.task}</span>
            {#if r.why}<span class="text-[10.5px] text-[var(--dim2)] truncate max-w-[120px]">{r.why}</span>{/if}
            <span class="font-mono text-[11px] text-[var(--dim2)] w-14 text-right shrink-0">{dur(r.duration_s)}</span>
            <span class="text-[10.5px] px-1.5 py-0.5 rounded shrink-0
              {r.result === 'ok' ? 'bg-[var(--green)]/20 text-[var(--green)]'
               : r.result === 'fail' ? 'bg-[var(--red)]/20 text-[var(--red)]'
               : 'bg-[var(--panel2)] text-[var(--dim2)]'}">
              {r.result === 'ok' ? '成功' : r.result === 'fail' ? '失败' : r.result}
            </span>
          </div>
        {/each}
      </div>
    {/if}
  </div>
</div>
