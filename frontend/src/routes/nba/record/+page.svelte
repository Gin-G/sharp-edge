<script lang="ts">
  import { onMount } from 'svelte';
  import { getNbaTrackRecord } from '$lib/api';
  import { cached, peek } from '$lib/cache';
  import { fmtOdds, fmtSigned } from '$lib/nflScreen';
  import type { NbaTally, NbaTrackRecord } from '$lib/types';
  import StatCard from '$lib/components/StatCard.svelte';

  const KEY = 'nba:record';
  const LABEL: Record<string, string> = {
    pts: 'Points', reb: 'Rebounds', ast: 'Assists', fg3m: 'Threes', pra: 'Pts+Reb+Ast',
    OVER: 'Overs', UNDER: 'Unders',
  };
  let data = peek<NbaTrackRecord>(KEY);
  let error = '';
  onMount(async () => {
    try {
      data = await cached(KEY, getNbaTrackRecord);
    } catch {
      error = "Couldn't load the record. Try again in a minute.";
    }
  });

  const tone = (r: string | null) =>
    r === 'WIN' ? 'text-emerald-400' : r === 'LOSS' ? 'text-red-400' : 'text-slate-500';
  const word = (r: string | null) =>
    ({ WIN: 'Won', LOSS: 'Lost', PUSH: 'Push', VOID: 'Void' })[r ?? ''] ?? 'Pending';
  $: groups = data ? [...Object.entries(data.by_market), ...Object.entries(data.by_side)] as [string, NbaTally][] : [];
</script>

<svelte:head><title>NBA Record — Sharp Edge</title></svelte:head>

{#if error}
  <div class="card border-red-800 bg-red-950/30 text-red-300 text-sm">{error}</div>
{:else if !data}
  <div class="card text-slate-400 text-sm">Loading record…</div>
{:else}
  {@const o = data.overall}
  <div class="space-y-6">
    <div class="grid grid-cols-2 lg:grid-cols-4 gap-4">
      <StatCard label="Record" value={`${o.wins}-${o.losses}`}
        sub={o.hit_rate != null ? `${o.hit_rate}% hit, ${o.expected}% expected` : `${o.pending} pending`} />
      <StatCard label="Units" value={o.roi != null ? fmtSigned(o.units, 2) : '—'}
        sub={o.roi != null ? `${fmtSigned(o.roi)}% ROI at one unit a pick` : 'Nothing settled yet'} />
      <StatCard label="Beat the close" value={data.clv.beat_close != null ? `${data.clv.beat_close}%` : '—'}
        sub={data.clv.mean_pts != null ? `${fmtSigned(data.clv.mean_pts, 2)} pts on average` : 'Nothing settled yet'} />
      <StatCard label="Two-leg parlays" value={`${data.cards.won}/${data.cards.settled}`}
        sub={data.cards.settled ? `${fmtSigned(data.cards.units, 2)} units` : 'Nothing settled yet'} />
    </div>

    {#if data.lines}
      {@const l = data.lines}
      <section class="card text-sm text-slate-300 space-y-1">
        <h2 class="text-sm font-semibold uppercase tracking-wider">Us against FanDuel</h2>
        <p>Across all {l.lines.toLocaleString()} settled lines, picked or not, the forecasting error is
          <span class="tabular-nums">{l.adjusted.toFixed(4)}</span> for our number and
          <span class="tabular-nums">{l.market.toFixed(4)}</span> for FanDuel's closing price. Lower is better, so
          {l.adjusted < l.market ? 'we are ahead.' : 'FanDuel is ahead.'}</p>
      </section>
    {/if}

    {#if groups.length}
      <section class="card overflow-x-auto p-0">
        <table class="w-full text-sm tabular-nums">
          <thead><tr class="border-b border-border text-xs text-slate-400 uppercase tracking-wider">
            <th class="text-left px-4 py-3">Split</th><th class="text-right px-4 py-3">Record</th>
            <th class="text-right px-4 py-3">Hit</th><th class="text-right px-4 py-3">Units</th>
            <th class="text-right px-4 py-3">Pending</th></tr></thead>
          <tbody>
            {#each groups as [k, t] (k)}
              <tr class="border-b border-border/50">
                <td class="px-4 py-2 text-slate-200">{LABEL[k] ?? k}</td>
                <td class="px-4 py-2 text-right text-slate-300">{t.wins}-{t.losses}</td>
                <td class="px-4 py-2 text-right text-slate-400">{t.hit_rate != null ? `${t.hit_rate}%` : '—'}</td>
                <td class="px-4 py-2 text-right text-slate-300">{t.roi != null ? fmtSigned(t.units, 2) : '—'}</td>
                <td class="px-4 py-2 text-right text-slate-500">{t.pending}</td>
              </tr>
            {/each}
          </tbody>
        </table>
      </section>
    {/if}

    <section class="card overflow-x-auto p-0">
      <h2 class="px-5 py-4 border-b border-border text-sm font-semibold text-slate-300 uppercase tracking-wider">Recent picks</h2>
      {#if !data.recent.length}
        <p class="px-5 py-4 text-sm text-slate-500">No picks recorded yet. They appear once a board is built before tip-off.</p>
      {:else}
        <table class="w-full text-sm tabular-nums">
          <thead><tr class="border-b border-border text-xs text-slate-400 uppercase tracking-wider">
            <th class="text-left px-4 py-3">Date</th><th class="text-left px-4 py-3">Pick</th>
            <th class="text-right px-4 py-3">Price</th>
            <th class="text-right px-4 py-3" title="How far the price moved our way by tip-off, in points of probability">Close</th>
            <th class="text-right px-4 py-3">Finished</th><th class="text-right px-4 py-3">Result</th></tr></thead>
          <tbody>
            {#each data.recent as r (r.pick_date + r.player + r.market)}
              <tr class="border-b border-border/50">
                <td class="px-4 py-2 text-slate-500 whitespace-nowrap">{r.pick_date.slice(5)}</td>
                <td class="px-4 py-2 text-slate-200 whitespace-nowrap">{r.player}
                  {r.pick_side === 'OVER' ? 'over' : 'under'} {r.pick_line} {(LABEL[r.market] ?? r.market).toLowerCase()}</td>
                <td class="px-4 py-2 text-right text-slate-300">{fmtOdds(r.pick_odds)}</td>
                <td class="px-4 py-2 text-right text-slate-400">
                  {r.clv != null ? fmtSigned(Math.round(r.clv * 10) / 10 || 0) : r.line !== r.pick_line ? `line ${r.line}` : '—'}</td>
                <td class="px-4 py-2 text-right text-slate-300">{r.actual ?? '—'}</td>
                <td class="px-4 py-2 text-right {tone(r.result)}">{word(r.result)}</td>
              </tr>
            {/each}
          </tbody>
        </table>
      {/if}
    </section>
  </div>
{/if}
