<script lang="ts">
  /** Every game line at FanDuel and DraftKings, better side marked. */
  import { onMount } from 'svelte';
  import { getGameLines } from '$lib/api';
  import { cached, peek } from '$lib/cache';
  import { fmtOdds } from '$lib/nflScreen';
  import type { GameLines, GameLineRow } from '$lib/types';

  export let sport: 'nba' | 'nfl';

  const key = `lines:${sport}`;
  const BOOK: Record<string, string> = { fanduel: 'FanDuel', draftkings: 'DraftKings' };
  const MARKETS = ['moneyline', 'spread', 'total'] as const;

  let data = peek<GameLines>(key, 60_000);
  let loading = !data;
  let error = '';

  async function go(force = false) {
    loading = true;
    error = '';
    try {
      data = await cached(key, () => getGameLines(sport), { force, ttl: 60_000 });
    } catch {
      error = "Couldn't read the lines right now. Try again in a minute.";
    } finally {
      loading = false;
    }
  }
  onMount(() => go());

  $: games = (() => {
    const m = new Map<string, { away: string; home: string; by: Record<string, GameLineRow> }>();
    for (const r of data?.rows ?? []) {
      const k = `${r.away}@${r.home}`;
      if (!m.has(k)) m.set(k, { away: r.away, home: r.home, by: {} });
      m.get(k)!.by[r.market] = r;
    }
    return [...m.values()];
  })();
  $: arbs = (data?.rows ?? []).filter((r) => r.arb);
  $: middles = (data?.rows ?? []).filter((r) => r.middle)
    .sort((x, y) => y.middle!.width - x.middle!.width);

  const signed = (n: number) => (n > 0 ? `+${n}` : n === 0 ? 'PK' : `${n}`);

  function side(r: GameLineRow, s: 'a' | 'b'): string {
    if (r.market === 'total') return s === 'a' ? 'Over' : 'Under';
    return s === 'a' ? r.away : r.home;
  }
  function num(r: GameLineRow, s: 'a' | 'b', line: number | null): string {
    if (line === null) return '';
    return r.market === 'total' ? `${line}` : signed(s === 'a' ? line : -line);
  }
  /** Better than the other book, not merely equal to it. */
  function best(r: GameLineRow, s: 'a' | 'b', book: string): boolean {
    if (r.quotes.length < 2) return false;
    const [x, y] = r.quotes;
    if (x[s] === y[s] && x.line === y.line) return false;
    return (s === 'a' ? r.best_a : r.best_b)?.book === book;
  }
</script>

<div class="space-y-6">
  <div class="flex items-center justify-between flex-wrap gap-3">
    <p class="text-sm text-slate-400">The better number and price on each side is highlighted.</p>
    <button
      class="px-3 py-1.5 rounded-lg text-sm font-medium bg-surface-700 text-slate-300 hover:bg-surface-600 disabled:opacity-50"
      on:click={() => go(true)} disabled={loading}
    >{loading ? 'Loading…' : 'Refresh'}</button>
  </div>

  {#if error}
    <div class="card border-red-800 bg-red-950/30 text-red-300 text-sm">{error}</div>
  {/if}
  {#if data?.error}
    <div class="card text-amber-300 text-sm">FanDuel's side is missing: {data.error}.</div>
  {/if}

  {#if data}
    <section class="card overflow-hidden p-0">
      <h2 class="px-5 py-4 border-b border-border text-sm font-semibold text-slate-300 uppercase tracking-wider">
        Arbitrage and middles
      </h2>
      {#if !arbs.length && !middles.length}
        <p class="px-5 py-4 text-sm text-slate-500">
          {data.books.length < 2 ? 'Nothing to compare until both books are in.' : 'None right now.'}
        </p>
      {:else}
        <ul class="divide-y divide-border/50 text-sm">
          {#each arbs as r (r.away + r.market)}
            <li class="px-5 py-3 text-slate-200">
              <span class="px-2 py-0.5 rounded bg-emerald-900/40 text-emerald-300 text-xs font-semibold mr-2">ARB +{r.arb?.return_pct}%</span>
              {r.away} @ {r.home} {r.market}: {r.arb?.stake_a_pct}% of the stake on {side(r, 'a')}
              at {BOOK[r.arb?.a ?? '']}, the rest on {side(r, 'b')} at {BOOK[r.arb?.b ?? '']}
            </li>
          {/each}
          {#each middles as r (r.away + r.market)}
            {#if r.middle}
              <li class="px-5 py-3 text-slate-300">
                <span class="px-2 py-0.5 rounded bg-surface-700 text-slate-300 text-xs font-semibold mr-2">MIDDLE {r.middle.width}</span>
                {r.away} @ {r.home}: {side(r, 'a')} {num(r, 'a', r.middle.a_line)} ({fmtOdds(r.middle.a_odds)}) at {BOOK[r.middle.a]},
                {side(r, 'b')} {num(r, 'b', r.middle.b_line)} ({fmtOdds(r.middle.b_odds)}) at {BOOK[r.middle.b]}
                <span class="text-slate-500">· costs {r.middle.miss_cost_pct}% when it misses</span>
              </li>
            {/if}
          {/each}
        </ul>
      {/if}
    </section>

    {#if !games.length}
      <div class="card text-sm text-slate-500">No upcoming games are priced yet.</div>
    {/if}
    <div class="grid gap-4 lg:grid-cols-2">
      {#each games as g (g.away + g.home)}
        <section class="card overflow-x-auto p-0">
          <table class="w-full text-sm tabular-nums">
            <thead>
              <tr class="border-b border-border text-xs text-slate-400">
                <th class="text-left px-4 py-3 text-sm font-semibold text-slate-200">{g.away} @ {g.home}</th>
                {#each data.books as b}<th class="text-right px-4 py-3 font-medium">{BOOK[b] ?? b}</th>{/each}
              </tr>
            </thead>
            <tbody>
              {#each MARKETS as m}
                {#if g.by[m]}
                  {@const r = g.by[m]}
                  {#each ['a', 'b'] as const as s}
                    <tr class={s === 'b' ? 'border-b border-border/50' : ''}>
                      <td class="px-4 py-1.5 text-slate-400">
                        {side(r, s)}{m === 'moneyline' ? ' to win' : ''}
                      </td>
                      {#each data.books as b}
                        {@const q = r.quotes.find((x) => x.book === b)}
                        <td class="px-4 py-1.5 text-right {q && best(r, s, b) ? 'text-emerald-400 font-semibold' : 'text-slate-300'}">
                          {#if q}{num(r, s, q.line)} <span class="ml-1">{fmtOdds(q[s])}</span>{:else}—{/if}
                        </td>
                      {/each}
                    </tr>
                  {/each}
                {/if}
              {/each}
            </tbody>
          </table>
        </section>
      {/each}
    </div>
  {:else if loading}
    <div class="card text-slate-400 text-sm">Loading lines…</div>
  {/if}
</div>
