<script lang="ts">
  import { onDestroy, onMount } from 'svelte';
  import { session } from '$lib/session';
  import { getTrackRecord, startBackfill, getBackfillStatus } from '$lib/api';
  import { cached, invalidate, peek } from '$lib/cache';
  import type { BackfillStatus } from '$lib/api';
  import type { TrackRecord } from '$lib/types';

  export let screen: 'hr' | 'batter';
  export let winLabel = 'HR';

  const cacheKey = `track-record:${screen}`;

  // This panel renders on both the batters and homers pages, so it remounts on
  // every switch between them — without the cache that's a full-season query
  // against Postgres each time.
  let data: TrackRecord | null = peek<TrackRecord>(cacheKey);
  let error = '';
  let loading = data === null;
  let showAll = false;
  let backfill: BackfillStatus | null = null;
  let backfillError = '';
  let pollTimer: ReturnType<typeof setTimeout> | null = null;

  const PREVIEW_ROWS = 15;

  async function loadRecord(force = false) {
    try {
      data = await cached(cacheKey, () => getTrackRecord(screen), { force });
    } catch (e) {
      error = e instanceof Error ? e.message : String(e);
    } finally {
      loading = false;
    }
  }

  async function pollBackfill() {
    try {
      backfill = await getBackfillStatus();
    } catch {
      backfill = null;
      return;
    }
    if (backfill?.running) {
      pollTimer = setTimeout(pollBackfill, 5000);
    } else if (pollTimer) {
      // A run just finished — it writes both screens, so drop every cached
      // record, not just this panel's.
      pollTimer = null;
      invalidate('track-record:');
      await loadRecord(true);
    }
  }

  async function runBackfill() {
    backfillError = '';
    const seasonStart = `${new Date().getFullYear()}-03-25`;
    try {
      await startBackfill(seasonStart);
      await pollBackfill();
    } catch (e) {
      backfillError = e instanceof Error ? e.message : String(e);
    }
  }

  onMount(async () => {
    await loadRecord();
    // Surface an already-running backfill (e.g. kicked off from the other page).
    try {
      const s = await getBackfillStatus();
      if (s.running) {
        backfill = s;
        pollTimer = setTimeout(pollBackfill, 5000);
      }
    } catch {
      /* endpoint unavailable — ignore */
    }
  });

  onDestroy(() => {
    if (pollTimer) clearTimeout(pollTimer);
  });

  function fmtRate(v: number | null | undefined): string {
    if (v === null || v === undefined) return '—';
    return v.toFixed(1) + '%';
  }

  function resultClass(result: string | null): string {
    if (result === 'WIN') return 'bg-emerald-600/20 text-emerald-300 border-emerald-600/30';
    if (result === 'LOSS') return 'bg-red-600/20 text-red-300 border-red-600/30';
    if (result === 'VOID') return 'bg-surface-600/50 text-slate-400 border-border';
    return 'bg-amber-600/20 text-amber-300 border-amber-600/30';
  }

  $: visiblePicks = showAll ? (data?.picks ?? []) : (data?.picks ?? []).slice(0, PREVIEW_ROWS);
</script>

<section class="card overflow-hidden p-0">
  <div class="px-5 py-4 border-b border-border flex items-center justify-between gap-3">
    <div class="flex items-baseline gap-3">
      <h2 class="text-sm font-semibold text-slate-300 uppercase tracking-wider">Track Record</h2>
      {#if data}
        <span class="text-xs text-slate-500">
          {data.overall.picks} picks · voids excluded from hit rate
        </span>
      {/if}
    </div>
    {#if data && !backfill?.running && $session?.is_owner}
      <button
        class="px-3 py-1.5 rounded-lg text-xs font-medium bg-indigo-600 text-white hover:bg-indigo-500 whitespace-nowrap"
        on:click={runBackfill}
        title="Regenerate and settle picks for the whole season using as-of stats"
      >{data.overall.picks === 0 ? 'Backfill season history' : 'Rebuild history'}</button>
    {/if}
  </div>

  {#if backfill?.running}
    <div class="px-5 py-3 border-b border-border bg-indigo-950/30 text-sm text-indigo-300 flex items-center gap-3">
      <div class="w-3.5 h-3.5 border-2 border-indigo-400 border-t-transparent rounded-full animate-spin"></div>
      Backfilling {backfill.current_date ?? '…'} — day {backfill.days_done}/{backfill.days_total},
      {backfill.picks_written} picks written
    </div>
  {/if}
  {#if backfillError}
    <div class="px-5 py-3 border-b border-border text-sm text-red-300">{backfillError}</div>
  {/if}

  {#if loading}
    <div class="px-5 py-6 text-sm text-slate-500">Loading track record…</div>
  {:else if error}
    <div class="px-5 py-6 text-sm text-red-300">{error}</div>
  {:else if data && data.overall.picks === 0}
    <div class="px-5 py-6 text-sm text-slate-500">
      No picks recorded yet — history builds up as the daily screen runs{#if $session?.is_owner}, or use
      “Backfill season history” above to generate it retroactively{/if}.
    </div>
  {:else if data}
    <!-- Summary row -->
    <div class="grid grid-cols-2 sm:grid-cols-4 gap-px bg-border/50">
      <div class="bg-surface-800 px-5 py-4">
        <p class="text-xs font-medium text-slate-400 uppercase tracking-wider">Hit Rate</p>
        <p class="text-2xl font-bold tabular-nums {(data.overall.hit_rate ?? 0) >= 50 ? 'text-emerald-400' : 'text-slate-100'}">
          {fmtRate(data.overall.hit_rate)}
        </p>
        <p class="text-xs text-slate-500">≥1 {winLabel} on the day</p>
      </div>
      <div class="bg-surface-800 px-5 py-4">
        <p class="text-xs font-medium text-slate-400 uppercase tracking-wider">Record</p>
        <p class="text-2xl font-bold tabular-nums text-slate-100">
          {data.overall.wins}<span class="text-slate-500">–</span>{data.overall.losses}
        </p>
        <p class="text-xs text-slate-500">wins–losses</p>
      </div>
      <div class="bg-surface-800 px-5 py-4">
        <p class="text-xs font-medium text-slate-400 uppercase tracking-wider">Voids</p>
        <p class="text-2xl font-bold tabular-nums text-slate-100">{data.overall.voids}</p>
        <p class="text-xs text-slate-500">didn't start — bet voids</p>
      </div>
      <div class="bg-surface-800 px-5 py-4">
        <p class="text-xs font-medium text-slate-400 uppercase tracking-wider">Pending</p>
        <p class="text-2xl font-bold tabular-nums text-slate-100">{data.overall.pending}</p>
        <p class="text-xs text-slate-500">awaiting results</p>
      </div>
    </div>

    <!-- Per-edge breakdown -->
    {#if data.by_tag.length > 0}
      <div class="px-5 py-4 border-t border-border">
        <p class="text-xs font-medium text-slate-400 uppercase tracking-wider mb-2">By Edge</p>
        <div class="overflow-x-auto">
          <table class="w-full text-sm">
            <thead>
              <tr class="text-xs font-medium text-slate-400 uppercase tracking-wider">
                <th class="text-left py-1.5 pr-3">Edge</th>
                <th class="text-right py-1.5 px-3">Picks</th>
                <th class="text-right py-1.5 px-3">W–L</th>
                <th class="text-right py-1.5 pl-3">Hit Rate</th>
              </tr>
            </thead>
            <tbody>
              {#each data.by_tag as t (t.tag)}
                <tr class="border-t border-border/50">
                  <td class="py-1.5 pr-3">
                    <span class="inline-block px-2 py-0.5 text-xs rounded bg-indigo-600/20 text-indigo-300 border border-indigo-600/30 whitespace-nowrap">{t.tag}</span>
                  </td>
                  <td class="py-1.5 px-3 text-right tabular-nums text-slate-300">{t.picks}</td>
                  <td class="py-1.5 px-3 text-right tabular-nums text-slate-300">{t.wins}–{t.losses}</td>
                  <td class="py-1.5 pl-3 text-right tabular-nums font-medium {(t.hit_rate ?? 0) >= 50 ? 'text-emerald-400' : 'text-slate-300'}">{fmtRate(t.hit_rate)}</td>
                </tr>
              {/each}
            </tbody>
          </table>
        </div>
      </div>
    {/if}

    <!-- Pick history -->
    <div class="border-t border-border">
      <div class="overflow-x-auto max-h-[400px] overflow-y-auto">
        <table class="w-full text-sm">
          <thead class="sticky top-0 bg-surface-800">
            <tr class="border-b border-border text-xs font-medium text-slate-400 uppercase tracking-wider">
              <th class="text-left px-5 py-3">Date</th>
              <th class="text-left px-3 py-3">Batter</th>
              <!-- The batter's own team, not the starter's. Half these names
                   don't ring a bell on their own, and without this the only
                   way to place a pick is to recognise the opposing pitcher and
                   work backwards from him. -->
              <th class="text-left px-3 py-3">Team</th>
              <th class="text-left px-3 py-3">Opp SP</th>
              {#if screen === 'hr'}
                <th class="text-right px-3 py-3">Score</th>
              {/if}
              <th class="text-left px-3 py-3">Tags</th>
              <th class="text-center px-3 py-3">Result</th>
              <th class="text-right px-5 py-3">{winLabel} / PA</th>
            </tr>
          </thead>
          <tbody>
            {#each visiblePicks as p (p.pick_date + p.batter)}
              <tr class="border-b border-border/50 hover:bg-surface-600/30">
                <td class="px-5 py-2 text-slate-400 text-xs whitespace-nowrap">{p.pick_date}</td>
                <td class="px-3 py-2 text-slate-200">{p.batter}</td>
                <td class="px-3 py-2 text-slate-400 whitespace-nowrap">{p.team ?? '—'}</td>
                <td class="px-3 py-2 text-slate-400">{p.opposing_pitcher ?? '—'}</td>
                {#if screen === 'hr'}
                  <td class="px-3 py-2 text-right tabular-nums text-slate-300">{p.score?.toFixed(1) ?? '—'}</td>
                {/if}
                <td class="px-3 py-2">
                  {#each (p.tags ?? '').split(',').filter(Boolean) as tag}
                    <span class="inline-block px-1.5 py-0.5 mr-1 text-[10px] rounded bg-indigo-600/20 text-indigo-300 border border-indigo-600/30 whitespace-nowrap">{tag}</span>
                  {/each}
                </td>
                <td class="px-3 py-2 text-center">
                  <span class="inline-block px-2 py-0.5 text-xs rounded border {resultClass(p.result)}">{p.result ?? 'PENDING'}</span>
                </td>
                <td class="px-5 py-2 text-right tabular-nums text-slate-300">
                  {screen === 'hr' ? (p.hr_actual ?? '—') : (p.hits_actual ?? '—')}<span class="text-xs text-slate-500"> /{p.pa_actual ?? '—'}</span>
                </td>
              </tr>
            {/each}
          </tbody>
        </table>
      </div>
      {#if (data.picks.length > PREVIEW_ROWS)}
        <button
          class="w-full px-5 py-2.5 text-xs font-medium text-slate-400 hover:text-slate-200 hover:bg-surface-600/30 border-t border-border"
          on:click={() => (showAll = !showAll)}
        >{showAll ? 'Show fewer' : `Show all ${data.picks.length} picks`}</button>
      {/if}
    </div>
  {/if}
</section>
