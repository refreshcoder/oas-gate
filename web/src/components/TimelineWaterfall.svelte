<script lang="ts">
  /**
   * 垂直时间轴：1 小时一刻度，每小时格内一行一个任务，只表达相对先后。
   *
   * 不按分钟定位、不按分钟数画高度——左侧是等距小时刻度，
   * 任务行按开始时间排序，行内写明 HH:MM、状态、时长。这样短任务也不会变成细线。
   */
  import {
    layoutAgenda, frameRows, toBars, hhmm,
    type BarState, type RunLike, type SchedLike, type StatLike,
  } from '../lib/waterfall';

  let {
    runs = [],
    schedule = [],
    stats = [],
    current = undefined,
    onopenlog = (_task: string) => {},
    onopenhistory = (_task: string) => {},
    onopendetail = (_rid: string) => {},
  }: {
    runs?: RunLike[];
    schedule?: SchedLike[];
    stats?: StatLike[];
    current?: { task?: string; task_label?: string; startedAt?: number };
    onopenlog?: (task: string) => void;
    onopenhistory?: (task: string) => void;
    onopendetail?: (rid: string) => void;
  } = $props();

  let now = $state(Date.now());
  let vh = $state(typeof window !== 'undefined' ? window.innerHeight : 900);
  let expanded = $state(false);

  $effect(() => {
    const tick = setInterval(() => (now = Date.now()), 30_000);
    const onResize = () => (vh = window.innerHeight);
    window.addEventListener('resize', onResize);
    return () => { clearInterval(tick); window.removeEventListener('resize', onResize); };
  });

  const nowDate = $derived(new Date(now));
  const nowMin = $derived(nowDate.getHours() * 60 + nowDate.getMinutes());
  const bars = $derived(toBars(runs, schedule, current, stats, nowDate));
  const lay = $derived(layoutAgenda(bars, nowMin, { hourH: 18, taskH: 18 }));

  const frameH = $derived(expanded ? lay.totalH : Math.min(640, Math.max(360, vh * 0.56)));
  const view = $derived(frameRows(lay, expanded ? 0 : frameH));

  const nowHour = $derived(nowDate.getHours());
  const RAIL = 48;

  const stDot: Record<BarState, string> = {
    ok: 'bg-[var(--green)]',
    fail: 'bg-[var(--red)]',
    abort: 'bg-[var(--amber)]',
    skip: 'bg-[var(--dim2)]',
    run: 'bg-[var(--blue)] animate-pulse',
    plan: 'border border-dashed border-[var(--dim2)]',
    missing: 'border border-dashed border-[var(--amber)]',
  };

  const stName: Record<BarState, string> = {
    ok: '完成', fail: '失败', abort: '中止', skip: '跳过',
    run: '运行中', plan: '计划', missing: '未执行',
  };

  const summary = $derived(lay.summary);
  const rate = $derived(summary.ok + summary.fail > 0
    ? Math.round((summary.ok / (summary.ok + summary.fail)) * 1000) / 10 : null);

  interface TaskRow { label: string; raw: string; n: number; ok: number; fail: number; avgMin: number; last: BarState; }
  const taskRows = $derived.by<TaskRow[]>(() => {
    const map = new Map<string, TaskRow>();
    for (const b of bars) {
      if (b.st === 'plan' || b.st === 'missing') continue;
      const key = b.label;
      const row = map.get(key) ?? { label: b.label, raw: b.raw, n: 0, ok: 0, fail: 0, avgMin: 0, last: b.st };
      row.n += 1;
      if (b.st === 'ok') row.ok += 1;
      if (b.st === 'fail') row.fail += 1;
      row.avgMin += Math.max(0, b.end - b.start);
      row.last = b.st;
      map.set(key, row);
    }
    return [...map.values()]
      .map((r) => ({ ...r, avgMin: r.n ? r.avgMin / r.n : 0 }))
      .sort((a, b) => b.n - a.n);
  });

  function durText(min: number): string {
    if (min >= 60) {
      const h = Math.floor(min / 60), m = Math.round(min % 60);
      return m ? `${h}h${m}m` : `${h}h`;
    }
    return `${Math.max(1, Math.round(min))}m`;
  }

  const nowInView = $derived(lay.nowY !== null
    && lay.nowY >= view.offset - 2 && lay.nowY <= view.offset + frameH);
</script>

<div>
  <div class="flex flex-wrap items-center gap-x-3 gap-y-1 mb-2 text-[11.5px] text-[var(--dim2)]">
    <span>完成 <b class="text-[var(--green)] font-mono">{summary.ok}</b></span>
    <span>失败 <b class="text-[var(--red)] font-mono">{summary.fail}</b></span>
    {#if summary.abort}<span>中止 <b class="text-[var(--amber)] font-mono">{summary.abort}</b></span>{/if}
    {#if summary.skip}<span>跳过 <b class="text-[var(--dim)] font-mono">{summary.skip}</b></span>{/if}
    {#if summary.run}<span>运行中 <b class="text-[var(--blue)] font-mono">{summary.run}</b></span>{/if}
    {#if summary.plan}<span>计划 <b class="text-[var(--dim)] font-mono">{summary.plan}</b></span>{/if}
    {#if summary.missing}<span>未执行 <b class="text-[var(--amber)] font-mono">{summary.missing}</b></span>{/if}
    {#if rate !== null}<span>成功率 <b class="font-mono text-[var(--text)]">{rate}%</b></span>{/if}
  </div>

  {#if bars.length === 0}
    <div class="rounded-[var(--r)] border border-[var(--line)] bg-[var(--panel)] p-6 text-center text-[12.5px] text-[var(--dim2)]">
      今天还没有运行记录。引擎跑起来后，任务会按小时刻度列出来。
    </div>
  {:else}
    <div class="flex items-center gap-2 mb-1.5 text-[11px] text-[var(--dim2)] min-h-[18px]">
      {#if view.hidden > 0}
        <span>更早 {view.hidden} 行已折叠</span>
        <button class="text-[11px] px-2 py-0.5 rounded border border-[var(--line)] text-[var(--dim)] hover:text-[var(--text)]"
          onclick={() => (expanded = true)}>展开全天</button>
      {:else if expanded}
        <button class="text-[11px] px-2 py-0.5 rounded border border-[var(--line)] text-[var(--dim)] hover:text-[var(--text)]"
          onclick={() => (expanded = false)}>收起</button>
      {:else}
        <span>按帧高显示最近部分</span>
      {/if}
      <div class="flex-1"></div>
      <span class="font-mono">00:00–24:00 · 1 小时/格</span>
    </div>

    <div class="rounded-[var(--r)] border border-[var(--line)] bg-[var(--panel)] px-3 py-2 overflow-hidden">
      <div class="relative" style="height:{expanded ? lay.totalH : frameH}px">
        <div class="absolute top-0 bottom-0 w-px bg-[var(--line2)]" style="left:{RAIL - 2}px"></div>
        {#each view.rows as r}
          {#if r.kind === 'hour'}
            <div class="absolute left-0 right-0 flex items-center gap-2" style="top:{r.y - view.offset}px;height:{r.h}px">
              <span class="text-[10px] font-mono text-[var(--dim2)] text-right shrink-0"
                style="width:{RAIL - 10}px">{String(r.hour).padStart(2, '0')}:00</span>
              <span class="w-2 h-px bg-[var(--line2)]"></span>
              <span class="flex-1 border-t border-[var(--line)]/50"></span>
              {#if r.hour === nowHour}
                <span class="text-[9px] font-mono text-[var(--red)] shrink-0">now</span>
              {/if}
            </div>
          {:else if r.bar}
            <button
              class="absolute left-0 right-0 flex items-center gap-2 text-left text-[11.5px] hover:bg-[var(--panel2)]/60 rounded"
              style="top:{r.y - view.offset}px;height:{r.h}px;padding-left:{RAIL + 4}px;padding-right:6px"
              title={`${r.bar.label} · ${stName[r.bar.st]} · ${hhmm(r.bar.start)}–${hhmm(r.bar.end)} · 查看详情`}
              onclick={() => (r.bar!.rid ? onopendetail(r.bar!.rid) : onopenlog(r.bar!.raw))}>
              <span class="font-mono text-[10px] text-[var(--dim2)] shrink-0 w-[34px]">{hhmm(r.bar.start)}</span>
              <span class="w-1.5 h-1.5 rounded-full shrink-0 {stDot[r.bar.st]}"></span>
              <span class="truncate flex-1">{r.bar.label}</span>
              {#if r.bar.st === 'plan' || r.bar.st === 'missing'}
                <span class="text-[10px] text-[var(--dim2)] shrink-0">{stName[r.bar.st]}</span>
              {:else if r.bar.st === 'run'}
                <span class="text-[10px] text-[var(--blue)] shrink-0">运行中</span>
              {:else}
                <span class="font-mono text-[10.5px] text-[var(--dim2)] shrink-0">{durText(r.bar.end - r.bar.start)}</span>
              {/if}
            </button>
          {/if}
        {/each}

        {#if nowInView && lay.nowY !== null}
          <div class="absolute text-[9.5px] font-mono text-[var(--red)] -translate-y-1/2"
            style="top:{lay.nowY - view.offset}px;width:{RAIL - 10}px;left:0;text-align:right">now</div>
        {/if}
      </div>
    </div>

    <div class="flex flex-wrap gap-x-3 gap-y-1 mt-2 text-[10.5px] text-[var(--dim2)]">
      <span><i class="inline-block w-2 h-2 rounded-full bg-[var(--green)] mr-1"></i>完成</span>
      <span><i class="inline-block w-2 h-2 rounded-full bg-[var(--red)] mr-1"></i>失败</span>
      <span><i class="inline-block w-2 h-2 rounded-full bg-[var(--amber)] mr-1"></i>中止</span>
      <span><i class="inline-block w-2 h-2 rounded-full bg-[var(--blue)] mr-1"></i>运行中</span>
      <span><i class="inline-block w-2 h-2 rounded-full border border-dashed border-[var(--dim2)] mr-1"></i>计划</span>
      <span><i class="inline-block w-2 h-2 rounded-full border border-dashed border-[var(--amber)] mr-1"></i>未执行</span>
      <span class="ml-auto">点任务 → 日志</span>
    </div>

    {#if taskRows.length}
      <details class="mt-3 rounded-[var(--r)] border border-[var(--line)] bg-[var(--panel)]">
        <summary class="px-4 py-2.5 text-[12px] text-[var(--dim)] cursor-pointer select-none">今日任务（{taskRows.length} 个）</summary>
        <div class="px-4 pb-3">
          {#each taskRows as t}
            <div class="flex items-center gap-3 text-[12px] py-1.5 border-b border-[var(--line)] last:border-0 cursor-pointer hover:bg-[var(--panel2)]/40 rounded px-1 -mx-1"
              role="button" tabindex="0"
              title={`在日志中查看 ${t.label}`}
              onclick={() => onopenlog(t.raw)}
              onkeydown={(e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); onopenlog(t.raw); } }}>
              <span class="flex-1 min-w-0 truncate">{t.label}</span>
              <span class="font-mono text-[11px] text-[var(--dim2)]">{t.n} 次</span>
              <span class="font-mono text-[11px] text-[var(--green)]">{t.ok}</span>
              {#if t.fail}<span class="font-mono text-[11px] text-[var(--red)]">{t.fail} 失败</span>{/if}
              <span class="font-mono text-[11px] text-[var(--dim2)]">均 {durText(t.avgMin)}</span>
              <button class="text-[10.5px] px-1.5 py-0.5 rounded border border-[var(--line)] text-[var(--dim2)] hover:text-[var(--text)] shrink-0"
                title={`在历史中查看 ${t.label}`}
                onclick={(e) => { e.stopPropagation(); onopenhistory(t.raw); }}>历史</button>
            </div>
          {/each}
        </div>
      </details>
    {/if}
  {/if}
</div>
