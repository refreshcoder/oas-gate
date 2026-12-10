<script lang="ts">
  /**
   * 垂直时间轴（waterfall），见 docs/UX-PLAN v3 §2。
   *
   * 时间从上往下；条高 ∝ 时长；≥12 分钟的空档折叠成一行（带真实时长）。
   * 同段内时间重叠的条并排两条泳道；点击条 = 打开日志并按任务过滤。
   */
  import {
    layoutVertical, toBars, hhmm, fmtGap,
    type Bar, type BarState, type RunLike, type SchedLike, type StatLike,
  } from '../lib/waterfall';

  let {
    runs = [],
    schedule = [],
    stats = [],
    current = undefined,
    onopenlog = (_task: string) => {},
  }: {
    runs?: RunLike[];
    schedule?: SchedLike[];
    stats?: StatLike[];
    current?: { task?: string; task_label?: string; startedAt?: number };
    onopenlog?: (task: string) => void;
  } = $props();

  let now = $state(Date.now());
  $effect(() => {
    const id = setInterval(() => (now = Date.now()), 30_000);
    return () => clearInterval(id);
  });

  const nowDate = $derived(new Date(now));
  const nowMin = $derived(nowDate.getHours() * 60 + nowDate.getMinutes());
  const bars = $derived(toBars(runs, schedule, current, stats, nowDate));
  const lay = $derived(layoutVertical(bars, nowMin, {}));

  const RAIL = 46;   // 左侧时刻导轨宽
  const TRACK = 58;  // 条形轨道宽

  const stColor: Record<BarState, string> = {
    ok: 'bg-[var(--green)]',
    fail: 'bg-[var(--red)]',
    abort: 'bg-[var(--amber)]',
    skip: 'bg-[var(--dim2)]',
    run: 'bg-[var(--blue)] animate-pulse',
    plan: 'border border-dashed border-[var(--dim2)] bg-transparent',
    missing: 'border border-dashed border-[var(--amber)] bg-[var(--amber)]/10',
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
      今天还没有运行记录。引擎跑起来后，任务会按时间从上往下排在这里。
    </div>
  {:else}
    <div class="rounded-[var(--r)] border border-[var(--line)] bg-[var(--panel)] px-2 py-3">
      <div class="relative" style="height:{lay.totalH}px;max-width:{RAIL + TRACK + 420}px">
        <!-- 泳道底 -->
        <div class="absolute top-0 bottom-0 border-l border-[var(--line)]/60" style="left:{RAIL - 8}px"></div>

        {#each lay.segs as s}
          {#if s.kind === 'idle'}
            <div class="absolute left-0 right-0 flex items-center gap-2 px-2 text-[10.5px] font-mono text-[var(--dim2)]"
              style="top:{s.y}px;height:{s.h}px">
              <span class="w-[40px] shrink-0 text-right">{hhmm(s.from)}</span>
              <span class="flex-1 border-t border-dashed border-[var(--line2)]"></span>
              <span class="shrink-0">空闲 {fmtGap(s.from, s.to)} · {hhmm(s.from)}–{hhmm(s.to)}</span>
            </div>
          {:else}
            <div class="absolute left-0 right-0" style="top:{s.y}px;height:{s.h}px">
              {#each s.ticks as t}
                <div class="absolute text-[10px] font-mono text-[var(--dim2)] -translate-y-1/2 text-right"
                  style="top:{t.y}px;width:{RAIL - 10}px;left:0">{t.label}</div>
              {/each}
              {#each s.bars as b}
                {@const laneW = TRACK / b.lanes}
                <button
                  class="absolute rounded-[3px] {stColor[b.bar.st]} disabled:opacity-100"
                  style="top:{b.y}px;height:{Math.max(3, b.h)}px;left:{RAIL + b.lane * laneW}px;width:{laneW - 3}px"
                  title={`${b.bar.label} · ${stName[b.bar.st]} · ${hhmm(b.bar.start)}–${hhmm(b.bar.end)} · ${durText(b.bar.end - b.bar.start)}${b.bar.why ? ' · ' + b.bar.why : ''}`}
                  aria-label={`${b.bar.label} ${stName[b.bar.st]} ${hhmm(b.bar.start)} 到 ${hhmm(b.bar.end)}`}
                  onclick={() => onopenlog(b.bar.raw)}
                ></button>
                {#if b.showLabel}
                <button
                  class="absolute left-0 text-left text-[11px] leading-[14px] break-all text-[var(--dim)] hover:text-[var(--text)]"
                  style="top:{Math.max(0, b.y - 1)}px;left:{RAIL + TRACK + 8}px;right:0"
                  onclick={() => onopenlog(b.bar.raw)}
                >{b.bar.label}
                  <span class="text-[10px] font-mono text-[var(--dim2)]">· {b.bar.st === 'plan' || b.bar.st === 'missing' ? stName[b.bar.st] + ' ' + hhmm(b.bar.start) : durText(b.bar.end - b.bar.start)}</span>
                </button>
                {/if}
              {/each}
            </div>
          {/if}
        {/each}

        {#if lay.nowY !== null}
          <div class="absolute left-0 right-0 border-t border-dashed border-[var(--red)]/80 pointer-events-none" style="top:{lay.nowY}px"></div>
          <div class="absolute text-[9.5px] font-mono text-[var(--red)] -translate-y-1/2" style="top:{lay.nowY}px;width:{RAIL - 10}px;left:0;text-align:right">now</div>
        {/if}
      </div>
    </div>

    <div class="flex flex-wrap gap-x-3 gap-y-1 mt-2 text-[10.5px] text-[var(--dim2)]">
      <span><i class="inline-block w-2 h-2 rounded-[2px] bg-[var(--green)] mr-1"></i>完成</span>
      <span><i class="inline-block w-2 h-2 rounded-[2px] bg-[var(--red)] mr-1"></i>失败</span>
      <span><i class="inline-block w-2 h-2 rounded-[2px] bg-[var(--amber)] mr-1"></i>中止</span>
      <span><i class="inline-block w-2 h-2 rounded-[2px] bg-[var(--blue)] mr-1"></i>运行中</span>
      <span><i class="inline-block w-2 h-2 rounded-[2px] border border-dashed border-[var(--dim2)] mr-1"></i>计划</span>
      <span><i class="inline-block w-2 h-2 rounded-[2px] border border-dashed border-[var(--amber)] mr-1"></i>未执行</span>
      <span class="ml-auto">点条 → 日志</span>
    </div>

    {#if taskRows.length}
      <details class="mt-3 rounded-[var(--r)] border border-[var(--line)] bg-[var(--panel)]">
        <summary class="px-4 py-2.5 text-[12px] text-[var(--dim)] cursor-pointer select-none">今日任务（{taskRows.length} 个）</summary>
        <div class="px-4 pb-3">
          {#each taskRows as t}
            <div class="flex items-center gap-3 text-[12px] py-1.5 border-b border-[var(--line)] last:border-0">
              <span class="flex-1 min-w-0 truncate">{t.label}</span>
              <span class="font-mono text-[11px] text-[var(--dim2)]">{t.n} 次</span>
              <span class="font-mono text-[11px] text-[var(--green)]">{t.ok}</span>
              {#if t.fail}<span class="font-mono text-[11px] text-[var(--red)]">{t.fail} 失败</span>{/if}
              <span class="font-mono text-[11px] text-[var(--dim2)]">均 {durText(t.avgMin)}</span>
            </div>
          {/each}
        </div>
      </details>
    {/if}
  {/if}
</div>
