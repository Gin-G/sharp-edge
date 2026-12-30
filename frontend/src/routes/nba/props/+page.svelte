<script lang="ts">
  import { onMount, onDestroy } from 'svelte';
  import { ApiError, getNbaScreen } from '$lib/api';
  import { cached, peek } from '$lib/cache';
  import { fmtOdds, fmtPct, fmtSigned, fmtKickoff, shortEvent } from '$lib/nflScreen';
  import type { NbaRow, NbaScreen } from '$lib/types';
  import PickPrices from '$lib/components/PickPrices.svelte';

  const KEY = 'nba:screen';
  let data = peek<NbaScreen>(KEY);
  let loading = !data;
  let error = '';
  let timer: ReturnType<typeof setTimeout> | undefined;
  let gone = false;

  async function go(force = false) {
    clearTimeout(timer);
    loading = true;
    error = '';
    try {
      const got = await cached(KEY, () => getNbaScreen(force), { force });
      if (gone) return;
      data = got;
      loading = false;
    } catch (e) {
      if (gone) return;
      // Still building: ask again shortly.
      if (e instanceof ApiError && e.status === 503) {
        timer = setTimeout(() => go(), (e.retryAfter ?? 5) * 1000);
        return;
      }
      error = "Couldn't build tonight's board. Try again in a minute.";
      loading = false;
    }
  }
  onMount(() => go());
  onDestroy(() => { gone = true; clearTimeout(timer); });

  let market = 'all';
  let search = '';
  let sortKey: 'edge' | 'player' | 'market' | 'tipoff' = 'edge';
  const SORTS = {
    edge: (a: NbaRow, b: NbaRow) => (b.edge_pts ?? -99) - (a.edge_pts ?? -99),
    player: (a: NbaRow, b: NbaRow) => a.player.localeCompare(b.player),
    market: (a: NbaRow, b: NbaRow) => a.market.localeCompare(b.market) || b.line - a.line,
    tipoff: (a: NbaRow, b: NbaRow) => a.tipoff.localeCompare(b.tipoff) || a.team.localeCompare(b.team),
  };
  $: label = (m: string) => data?.labels[m] ?? m;
  $: rows = (data?.rows ?? [])
    .filter((r) => (market === 'all' || r.market === market)
      && (!search || `${r.player} ${r.team}`.toLowerCase().includes(search.toLowerCase())))
    .sort(SORTS[sortKey]);
  $: injured = (data?.injuries ?? []).filter((i) => i.status);
</script>

<svelte:head><title>NBA Props — Sharp Edge</title></svelte:head>

<div class="space-y-6">
  <div class="flex items-center justify-between flex-wrap gap-3">
    <p class="text-sm text-slate-400">
      {#if data}{new Date(`${data.date}T12:00`).toLocaleDateString(undefined, { weekday: 'long', month: 'long', day: 'numeric' })}{/if}
    </p>
    <button
      class="px-3 py-1.5 rounded-lg text-sm font-medium bg-surface-700 text-slate-300 hover:bg-surface-600 disabled:opacity-50"
      on:click={() => go(true)} disabled={loading}
    >{loading ? 'Loading…' : 'Refresh'}</button>
  </div>

  {#if error}
    <div class="card border-red-800 bg-red-950/30 text-red-300 text-sm">{error}</div>
  {/if}

  {#if !data && loading}
    <div class="card text-slate-400 text-sm flex items-center gap-3">
      <div class="w-4 h-4 border-2 border-indigo-500 border-t-transparent rounded-full animate-spin"></div>
      Building tonight's board…
    </div>
  {:else if data}
    <div class="card text-sm text-amber-200/90 border-amber-900/60 bg-amber-950/20">
      These picks are unproven. The projections beat simple averages in testing, but old prop
      prices aren't available to test against, so whether they beat FanDuel is still being
      measured. See <a class="underline hover:text-amber-100" href="/nba/record">Record</a>.
    </div>

    {#if data.odds.error}
      <div class="card text-sm text-amber-300">FanDuel's prices couldn't be refreshed.</div>
    {/if}

    {#if data.card.legs.length}
      <section class="card space-y-3">
        <div class="flex items-baseline justify-between flex-wrap gap-2">
          <h2 class="text-sm font-semibold text-slate-300 uppercase tracking-wider">Two-leg parlay</h2>
          <span class="text-sm text-slate-400 tabular-nums">
            pays {data.card.decimal_odds?.toFixed(2)}x · {fmtPct(data.card.p, 0)} by our number
          </span>
        </div>
        <ul class="space-y-1.5 text-sm text-slate-200">
          {#each data.card.legs as r (r.key)}
            <li>{r.player} {r.side === 'OVER' ? 'over' : 'under'} {r.line} {label(r.market).toLowerCase()}
              <span class="text-slate-400 tabular-nums">{fmtOdds(r.odds)}</span></li>
          {/each}
        </ul>
        {#if data.card.betslip_url}
          <a class="inline-block px-3 py-1.5 rounded-lg text-sm font-medium bg-indigo-600 text-white hover:bg-indigo-500"
            href={data.card.betslip_url} target="_blank" rel="noopener">Open in FanDuel</a>
        {/if}
      </section>
    {/if}

    <section class="card overflow-hidden p-0">
      <h2 class="px-5 py-4 border-b border-border text-sm font-semibold text-slate-300 uppercase tracking-wider">
        Picks
      </h2>
      {#if !data.picks.length}
        <p class="px-5 py-4 text-sm text-slate-500">
          {data.rows.length ? 'Nothing stands out on this board.' : 'No player lines are posted for today yet.'}
        </p>
      {:else}
        <ul class="divide-y divide-border/50">
          {#each data.picks as r (r.key)}
            <li class="px-5 py-3 flex items-center gap-x-4 gap-y-1 flex-wrap text-sm">
              <span class="text-slate-100 font-medium">{r.player}
                <span class="text-slate-500 font-normal">{r.team}</span></span>
              <span class="{r.side === 'OVER' ? 'text-emerald-400' : 'text-sky-400'} font-medium">
                {r.side === 'OVER' ? 'Over' : 'Under'} {r.line} {label(r.market).toLowerCase()}</span>
              <span class="text-slate-300 tabular-nums">{fmtOdds(r.odds)}</span>
              <span class="text-slate-400 tabular-nums">we say {r.adjusted?.toFixed(1)}, {fmtPct(r.p_side, 0)} likely</span>
              <span class="text-slate-500 text-xs ml-auto">{shortEvent(r.event)} · {fmtKickoff(r.tipoff)}</span>
            </li>
          {/each}
        </ul>
      {/if}
    </section>

    <PickPrices sport="nba" labels={data.labels} />

    <section class="card overflow-hidden p-0">
      <div class="px-5 py-4 border-b border-border flex items-center gap-3 flex-wrap">
        <h2 class="text-sm font-semibold text-slate-300 uppercase tracking-wider mr-auto">Every line</h2>
        <input class="px-3 py-1.5 rounded-lg text-sm bg-surface-700 border border-border text-slate-200 placeholder-slate-500 w-40"
          placeholder="Player or team" aria-label="Filter by player or team" bind:value={search} />
        <select class="px-3 py-1.5 rounded-lg text-sm bg-surface-700 border border-border text-slate-200"
          aria-label="Market" bind:value={market}>
          <option value="all">All markets</option>
          {#each Object.entries(data.labels) as [k, v]}<option value={k}>{v}</option>{/each}
        </select>
        <select class="px-3 py-1.5 rounded-lg text-sm bg-surface-700 border border-border text-slate-200"
          aria-label="Sort by" bind:value={sortKey}>
          <option value="edge">Biggest edge</option>
          <option value="tipoff">Tip-off</option>
          <option value="player">Player</option>
          <option value="market">Market</option>
        </select>
      </div>
      <div class="overflow-x-auto max-h-[70vh] overflow-y-auto">
        <table class="w-full text-sm tabular-nums">
          <thead class="sticky top-0 bg-surface-800">
            <tr class="border-b border-border text-xs font-medium text-slate-400 uppercase tracking-wider">
              <th class="text-left px-4 py-3">Player</th>
              <th class="text-left px-4 py-3">Line</th>
              <th class="text-right px-4 py-3">Over / under</th>
              <th class="text-right px-4 py-3" title="From his recent minutes and rates, the opponent, and who is out">Projection</th>
              <th class="text-right px-4 py-3" title="How much bigger or smaller FanDuel's lines say his role is tonight. 1.00 is his usual.">Role</th>
              <th class="text-right px-4 py-3" title="The projection scaled to that role. This is what the edge is measured on.">Adjusted</th>
              <th class="text-right px-4 py-3" title="Points of probability over FanDuel's price with the margin removed">Edge</th>
              <th class="text-left px-4 py-3">Verdict</th>
            </tr>
          </thead>
          <tbody>
            {#each rows as r (r.key + r.market)}
              <tr class="border-b border-border/50 hover:bg-surface-600/30">
                <td class="px-4 py-2 text-slate-200 font-medium whitespace-nowrap">{r.player}
                  <span class="text-slate-500 font-normal">{r.team}</span></td>
                <td class="px-4 py-2 text-slate-300 whitespace-nowrap">{r.line} {label(r.market)}</td>
                <td class="px-4 py-2 text-right text-slate-400 whitespace-nowrap">{fmtOdds(r.over)} / {fmtOdds(r.under)}</td>
                <td class="px-4 py-2 text-right text-slate-400">{r.projection.toFixed(1)}</td>
                <td class="px-4 py-2 text-right text-slate-500">{r.role?.toFixed(2) ?? '—'}</td>
                <td class="px-4 py-2 text-right text-slate-200">{r.adjusted?.toFixed(1) ?? '—'}</td>
                <td class="px-4 py-2 text-right text-slate-300 whitespace-nowrap">
                  {r.edge_pts != null ? `${r.side === 'OVER' ? 'Over' : 'Under'} ${fmtSigned(r.edge_pts)}` : '—'}</td>
                <td class="px-4 py-2 text-xs whitespace-nowrap {r.pick ? 'text-emerald-400 font-semibold' : 'text-slate-500'}">
                  {r.pick ? 'Pick' : r.reason}</td>
              </tr>
            {:else}
              <tr><td colspan="8" class="px-5 py-6 text-slate-500">Nothing matches.</td></tr>
            {/each}
          </tbody>
        </table>
      </div>
    </section>

    {#if injured.length}
      <details class="card text-sm">
        <summary class="cursor-pointer text-slate-300">Injury report for tonight's teams ({injured.length})</summary>
        <ul class="mt-3 grid gap-1.5 sm:grid-cols-2 lg:grid-cols-3">
          {#each injured as i (i.key)}
            <li class="text-slate-400"><span class="text-slate-500">{i.team}</span> {i.player}
              <span class={i.status === 'Out' ? 'text-red-400' : 'text-amber-400'}>{i.status}</span></li>
          {/each}
        </ul>
      </details>
    {/if}
  {/if}
</div>
