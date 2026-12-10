<script lang="ts">
  /**
   * 垂直时间轴（waterfall），见 docs/UX-PLAN v3 §2。
   *
   * 固定帧高（clamp(360px, 56vh, 640px)）：
   *   - 连续同任务运行（<30 分钟）合并成一行「×N」；
   *   - ≥30 分钟空档压成空闲行，其余小空档 8px；
   *   - 行高 14–64px，标签每行一个，不重叠；
   *   - 聚合后仍超出帧高：只显示最近部分 + 「展开全天」（主页面仍只有一个滚动条）。
   */
  import {
    layoutVertical, frameRows, toBars, hhmm, fmtGap,
    type BarState, type RunLike, type SchedLike, type StatLike,
  } from '../lib/waterfall';

  let {
    runs = [],
    schedule = [],
    stats = [],
    current = undefined,
    onopenlog = (_task: string) => {},
    onopenhistory = (_task: string) => {},
  }: {
    runs?: RunLike[];
    schedule?: SchedLike[];
    stats?: StatLike[];
    current?: { task?: string; task_label?: string; startedAt?: number };
    onopenlog?: (task: string) => void;
    onopenhistory?: (task: string) => void;
  } = $props();

  let now = $state(Date.now());
  let vh = $state(typeof window !== 'undefined' ? window.innerHeight : 900);
  let expanded = $state(false);
  /** 0 = 今天；720/180 = 最近 12h / 3h（只看这段时间，统计也跟着变） */
  let range = $state(0);

  $effect(() => {
    const tick = setInterval(() => (now = Date.now()), 30_000);
    const onResize = () => (vh = window.innerHeight);
    window.addEventListener('resize', onResize);
    return () => { clearInterval(tick); window.removeEventListener('resize', onResize); };
  });

  const nowDate = $derived(new Date(now));
  const nowMin = $derived(nowDate.getHours() * 60 + nowDate.getMinutes());
  const barsAll = $derived(toBars(runs, schedule, current, stats, nowDate));
  const bars = $derived.by(() => {
    if (!range) return barsAll;
    const lo = nowMin - range, hi = nowMin + range;
    return barsAll.filter((b) => (b.st === 'plan' || b.st === 'missing')
      ? b.start >= lo && b.start <= hi
      : b.end >= lo);
  });
  const lay = $derived(layoutVertical(bars, nowMin, {}));

  const frameH = $derived(expanded ? lay.totalH : Math.min(640, Math.max(360, vh * 0.56)));
  const view = $derived(frameRows(lay, expanded ? 0 : frameH));

  const RAIL = 50;   // 左侧时刻导轨宽
  const TRACK = 64;  // 条形轨道宽

  const stColor: Record<BarState, string> = {
    ok: 'bg-[var(--green)]',
    fail: 'bg-[var(--red)]',
    abort: 'bg-[var(--amber)]',
    skip: 'bg-[var(--dim2)]',
    run: 'bg-[var(--blue)] animate-pulse',
    plan: 'border border-dashed border-[var(--dim2)] bg-[var(--panel2)]/40',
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
    <span class="ml-auto flex items-center gap-1">
      {#each [[0, '今天'], [720, '12h'], [180, '3h']] as [v, label]}
        <button
          class="text-[10.5px] px-1.5 py-0.5 rounded border {range === v
            ? 'border-[var(--blue)]/60 text-[var(--text)] bg-[var(--panel2)]'
            : 'border-[var(--line)] text-[var(--dim2)] hover:text-[var(--dim)]'}"
          onclick={() => { range = v; expanded = false; }}
          aria-pressed={range === v}
        >{label}</button>
      {/each}
    </span>
  </div>

  {#if bars.length === 0}
    <div class="rounded-[var(--r)] border border-[var(--line)] bg-[var(--panel)] p-6 text-center text-[12.5px] text-[var(--dim2)]">
      {range ? '这段时间' : '今天'}还没有运行记录。引擎跑起来后，任务会按时间从上往下排在这里。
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
        <span>按帧高适配（{Math.min(100, Math.round(frameH / Math.max(1, lay.totalH) * 100))}% 可见）</span>
      {/if}
      <div class="flex-1"></div>
      <span class="font-mono">{hhmm(0)}–24:00</span>
    </div>

    <div class="rounded-[var(--r)] border border-[var(--line)] bg-[var(--panel)] px-3 py-3 overflow-hidden">
      <div class="relative" style="height:{expanded ? lay.totalH : frameH}px;max-width:{RAIL + TRACK + 460}px">
        {#each view.rows as r}
          {#if r.kind === 'idle'}
            <div class="absolute left-0 right-0 flex items-center gap-2 px-1 text-[10.5px] font-mono text-[var(--dim2)]"
              style="top:{r.y - view.offset}px;height:{r.h}px">
              <span class="w-[40px] shrink-0 text-right">{hhmm(r.from)}</span>
              <span class="flex-1 border-t border-dashed border-[var(--line2)]"></span>
              <span class="shrink-0">空闲 {fmtGap(r.from, r.to)} · {hhmm(r.from)}–{hhmm(r.to)}</span>
            </div>
          {:else}
            <div
              class="absolute left-0 right-0 rounded-[3px] cursor-pointer hover:bg-[var(--panel2)]/50 focus:outline-none focus-visible:ring-1 focus-visible:ring-[var(--blue)]"
              style="top:{r.y - view.offset}px;height:{r.h}px"
              role="button" tabindex="0"
              aria-label={`${r.bar.label} ${stName[r.bar.st]} ${hhmm(r.bar.start)} 到 ${hhmm(r.bar.end)}`}
              onclick={(e) => { if (e.target !== e.currentTarget) return; onopenlog(r.bar.raw); }}
              onkeydown={(e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); onopenlog(r.bar.raw); } }}
            >
              <div class="absolute text-[10px] font-mono text-[var(--dim2)] text-right leading-[14px]"
                style="left:0;width:{RAIL - 10}px;top:0">{hhmm(r.bar.start)}</div>
              <button
                class="absolute rounded-[3px] {stColor[r.bar.st]}"
                style="left:{RAIL}px;width:{TRACK}px;top:0;height:{r.stripH}px"
                title={`${r.bar.label}${(r.bar.count ?? 1) > 1 ? ' ×' + r.bar.count : ''} · ${stName[r.bar.st]} · ${hhmm(r.bar.start)}–${hhmm(r.bar.end)}${r.bar.why ? ' · ' + r.bar.why : ''}`}
                aria-label={`${r.bar.label} ${stName[r.bar.st]} ${hhmm(r.bar.start)} 到 ${hhmm(r.bar.end)}`}
                onclick={() => onopenlog(r.bar.raw)}
              ></button>
              <button
                class="absolute left-0 text-left text-[11.5px] leading-[15px] truncate text-[var(--dim)] hover:text-[var(--text)]"
                style="left:{RAIL + TRACK + 8}px;right:0;top:0"
                title={`${r.bar.label} · ${stName[r.bar.st]} · ${hhmm(r.bar.start)}–${hhmm(r.bar.end)}`}
                onclick={() => onopenlog(r.bar.raw)}
              >{r.bar.label}{#if (r.bar.count ?? 1) > 1}<span class="text-[10px] font-mono text-[var(--dim2)]"> ×{r.bar.count}</span>{/if}
                <span class="text-[10px] font-mono text-[var(--dim2)]">· {r.bar.st === 'plan' || r.bar.st === 'missing'
                  ? `${stName[r.bar.st]} ${hhmm(r.bar.start)}`
                  : (r.bar.count ?? 1) > 1
                    ? `${durText(r.bar.busy ?? (r.bar.end - r.bar.start))} · ${hhmm(r.bar.start)}–${hhmm(r.bar.end)}`
                    : `${durText(r.bar.end - r.bar.start)} · ${hhmm(r.bar.start)}–${hhmm(r.bar.end)}`}</span>
              </button>
            </div>
          {/if}
        {/each}

        {#if nowInView && lay.nowY !== null}
          <div class="absolute left-0 right-0 border-t border-dashed border-[var(--red)]/80 pointer-events-none" style="top:{lay.nowY - view.offset}px"></div>
          <div class="absolute text-[9.5px] font-mono text-[var(--red)] -translate-y-1/2" style="top:{lay.nowY - view.offset}px;width:{RAIL - 10}px;left:0;text-align:right">now</div>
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
