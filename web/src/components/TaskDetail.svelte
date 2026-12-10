<script lang="ts">
  /**
   * 单次任务运行详情：运行时间 / 资源收益 / 邀请日志 / 关键步骤 / 告警。
   *
   * 数据全部来自 events 表：task.started/finished、task.step、log（含 RES_SNAPSHOT）。
   * 不编数：资源收益是运行前后最近两条快照的差值，邀请只展示日志原文。
   */
  import type { RunDetail } from '../lib/types';

  let {
    data = null,
    loading = false,
    onopenlog = (_task: string) => {},
    onopenhistory = (_task: string) => {},
  }: {
    data?: RunDetail | null;
    loading?: boolean;
    onopenlog?: (task: string) => void;
    onopenhistory?: (task: string) => void;
  } = $props();

  const resultText: Record<string, string> = {
    ok: '完成', fail: '失败', abort: '中止', skip: '跳过', unknown: '未知',
  };
  const resultCls: Record<string, string> = {
    ok: 'text-[var(--green)] border-[var(--green)]/40 bg-[var(--green)]/10',
    fail: 'text-[var(--red)] border-[var(--red)]/40 bg-[var(--red)]/10',
    abort: 'text-[var(--amber)] border-[var(--amber)]/40 bg-[var(--amber)]/10',
    skip: 'text-[var(--dim)] border-[var(--line2)] bg-[var(--panel2)]',
    unknown: 'text-[var(--dim2)] border-[var(--line2)] bg-[var(--panel2)]',
  };

  function fmtDur(s: number | null | undefined): string {
    if (s == null || !Number.isFinite(s)) return '—';
    const sec = Math.max(0, Math.round(s));
    if (sec < 60) return `${sec}s`;
    const m = Math.floor(sec / 60), r = sec % 60;
    return r ? `${m}m${r}s` : `${m}m`;
  }

  function fmtTime(iso: string | null | undefined): string {
    if (!iso) return '—';
    const m = /T(\d{2}:\d{2}:\d{2})/.exec(iso);
    return m ? m[1] : iso.slice(11, 19) || iso;
  }

  function fmtNum(n: number): string {
    return n.toLocaleString('zh-CN');
  }

  const hasRewards = $derived(!!data && (data.rewards.fields.length > 0
    || data.rewards.currencies.length > 0 || data.rewards.lines.length > 0
    || data.rewards.battles > 0));
</script>

{#if loading}
  <div class="text-[12.5px] text-[var(--dim2)] py-8 text-center">正在读取运行记录…</div>
{:else if !data}
  <div class="text-[12.5px] text-[var(--dim2)] py-8 text-center">这条运行记录已不存在（可能被保留期清理）。</div>
{:else}
  <div class="space-y-3">
    <!-- 概览 -->
    <div class="rounded-[var(--r)] border border-[var(--line)] bg-[var(--panel2)]/40 p-3.5">
      <div class="flex items-center gap-2 flex-wrap">
        <span class="text-[15px] font-semibold">{data.label}</span>
        <span class="text-[10.5px] px-1.5 py-0.5 rounded border {resultCls[data.result] ?? resultCls.unknown}">
          {resultText[data.result] ?? data.result}
        </span>
        <span class="text-[10.5px] text-[var(--dim2)] font-mono">{data.task}</span>
      </div>
      <div class="grid grid-cols-2 sm:grid-cols-4 gap-2 mt-3 text-[12px]">
        <div><div class="text-[10.5px] text-[var(--dim2)]">开始</div><div class="font-mono">{fmtTime(data.started_at)}</div></div>
        <div><div class="text-[10.5px] text-[var(--dim2)]">结束</div><div class="font-mono">{fmtTime(data.at)}</div></div>
        <div><div class="text-[10.5px] text-[var(--dim2)]">用时</div><div class="font-mono text-[var(--text)]">{fmtDur(data.duration_s)}</div></div>
        <div><div class="text-[10.5px] text-[var(--dim2)]">日志</div><div class="font-mono">{data.log_count} 条</div></div>
      </div>
    </div>

    <!-- 结算收益 -->
    <div class="rounded-[var(--r)] border border-[var(--line)] bg-[var(--panel)] p-3.5">
      <div class="flex items-center gap-2 mb-2">
        <span class="text-[12.5px] font-medium">结算收益</span>
        {#if data.rewards.battles}<span class="text-[10.5px] text-[var(--dim2)]">结算 {data.rewards.battles} 次</span>{/if}
      </div>

      {#if data.rewards.fields.length}
        <div class="grid grid-cols-1 sm:grid-cols-2 gap-1.5">
          {#each data.rewards.fields as f}
            <div class="flex items-center gap-2 text-[12px] rounded border border-[var(--line)] bg-[var(--panel2)]/40 px-2 py-1.5">
              <span class="text-[var(--dim)] w-[42px] shrink-0">{f.label}</span>
              <span class="font-mono text-[10.5px] text-[var(--dim2)]">{fmtNum(f.before)}</span>
              <span class="text-[var(--dim2)]">→</span>
              <span class="font-mono text-[11px]">{fmtNum(f.after)}</span>
              <span class="ml-auto font-mono text-[11.5px] {f.delta > 0 ? 'text-[var(--green)]' : f.delta < 0 ? 'text-[var(--red)]' : 'text-[var(--dim2)]'}">
                {f.delta > 0 ? '+' : ''}{fmtNum(f.delta)}
              </span>
            </div>
          {/each}
        </div>
        <div class="text-[10px] text-[var(--dim2)] mt-1.5">
          快照 {fmtTime(data.rewards.before_at)} → {fmtTime(data.rewards.after_at)} · {data.rewards.note}
        </div>
      {:else if !hasRewards}
        <div class="text-[11.5px] text-[var(--dim2)]">该时段没有资源快照，也没有可识别的结算日志。</div>
      {/if}

      {#if data.rewards.currencies.length}
        <div class="flex flex-wrap gap-1.5 mt-2">
          {#each data.rewards.currencies as c}
            <span class="text-[11px] px-1.5 py-0.5 rounded bg-[var(--green)]/10 text-[var(--green)] border border-[var(--green)]/30">
              {c.name} +{fmtNum(c.value)}
            </span>
          {/each}
        </div>
      {/if}

      {#if data.rewards.lines.length}
        <details class="mt-2">
          <summary class="text-[11px] text-[var(--dim2)] cursor-pointer select-none">结算相关日志（{data.rewards.lines.length} 条）</summary>
          <ul class="mt-1 space-y-0.5">
            {#each data.rewards.lines.slice(0, 30) as line}
              <li class="text-[11px] text-[var(--dim2)] font-mono break-all">{line}</li>
            {/each}
          </ul>
        </details>
      {/if}
    </div>

    <!-- 邀请玩家 -->
    <div class="rounded-[var(--r)] border border-[var(--line)] bg-[var(--panel)] p-3.5">
      <div class="flex items-center gap-2 mb-2">
        <span class="text-[12.5px] font-medium">邀请玩家</span>
        {#if data.invites.failed}<span class="text-[10.5px] text-[var(--red)]">失败 {data.invites.failed} 次</span>{/if}
      </div>
      {#if data.invites.lines.length}
        <ul class="space-y-0.5">
          {#each data.invites.lines as line}
            <li class="text-[11.5px] text-[var(--dim)] font-mono break-all">{line}</li>
          {/each}
        </ul>
      {:else}
        <div class="text-[11.5px] text-[var(--dim2)]">本次运行没有邀请记录（单人任务或日志未输出邀请动作）。</div>
      {/if}
      <div class="text-[10px] text-[var(--dim2)] mt-1.5">{data.invites.note}</div>
    </div>

    <!-- 关键步骤 -->
    {#if data.steps.length}
      <div class="rounded-[var(--r)] border border-[var(--line)] bg-[var(--panel)] p-3.5">
        <div class="text-[12.5px] font-medium mb-2">关键步骤（{data.steps.length}）</div>
        <div class="space-y-1">
          {#each data.steps as s}
            <div class="flex items-center gap-2 text-[11.5px]">
              <span class="font-mono text-[10px] text-[var(--dim2)] w-[52px] shrink-0">{fmtTime(s.t)}</span>
              <span class="font-mono text-[10px] text-[var(--dim2)] w-[40px] shrink-0 text-right">
                {s.rel_s == null ? '' : `+${s.rel_s}s`}
              </span>
              <span class="w-1.5 h-1.5 rounded-full bg-[var(--blue)]/70 shrink-0"></span>
              <span class="truncate">{s.step}</span>
            </div>
          {/each}
        </div>
      </div>
    {/if}

    <!-- 告警 -->
    {#if data.warnings.length}
      <div class="rounded-[var(--r)] border border-[var(--amber)]/30 bg-[var(--amber)]/5 p-3.5">
        <div class="text-[12.5px] font-medium text-[var(--amber)] mb-1.5">告警 / 异常（{data.warnings.length}）</div>
        <ul class="space-y-0.5">
          {#each data.warnings as w}
            <li class="text-[11px] text-[var(--dim)] font-mono break-all">{w}</li>
          {/each}
        </ul>
      </div>
    {/if}

    <div class="flex flex-wrap gap-2 pt-1">
      <button class="text-[11.5px] px-2.5 py-1.5 rounded border border-[var(--line)] text-[var(--dim)] hover:text-[var(--text)]"
        onclick={() => onopenlog(data.task)}>查看完整日志</button>
      <button class="text-[11.5px] px-2.5 py-1.5 rounded border border-[var(--line)] text-[var(--dim)] hover:text-[var(--text)]"
        onclick={() => onopenhistory(data.task)}>该任务历史</button>
    </div>
  </div>
{/if}
