<script lang="ts">
  /** Our picks priced at every book, and any arbitrage in the same games. */
  import { onMount } from 'svelte';
  import { checkPickPrices, getPickPrices } from '$lib/api';
  import { fmtOdds, fmtKickoff, MARKET_LABEL, shortEvent } from '$lib/nflScreen';
  import type { PickPrices } from '$lib/types';

  export let sport: 'mlb' | 'nba' | 'nfl';
  export let labels: Record<string, string> = MARKET_LABEL;

  const BOOK: Record<string, string> = {
    fanduel: 'FanDuel', draftkings: 'DraftKings', betmgm: 'BetMGM', espnbet: 'ESPN Bet',
  };
  const name = (b: string) => BOOK[b] ?? b;
  const label = (m: string) => (labels[m] ?? m).toLowerCase();

  let data: PickPrices | null = null;
  let checking = false;
  let error = '';
  let stake = 100;

  onMount(async () => {
    // The board stands on its own, so a failure here just leaves this out.
    try { data = await getPickPrices(sport); } catch { /* leave it out */ }
  });

  async function check() {
    checking = true;
    error = '';
    try {
      data = await checkPickPrices(sport);
    } catch {
      error = "Couldn't check the other books. Try again in a minute.";
    } finally {
      checking = false;
    }
  }

  $: rows = data?.rows ?? [];
  // FanDuel first: it is what the others are measured against.
  $: books = [...(data?.books ?? [])].sort((a, b) => +(b === 'fanduel') - +(a === 'fanduel'));
  $: beaten = rows.filter((r) => r.best).length;
  $: priced = rows.filter((r) => Object.keys(r.quotes).length > 0).length;

  /** The best price, or level with it. */
  function wins(r: PickPrices['rows'][number], b: string): boolean {
    const top = r.best ? r.quotes[r.best] : null;
    const q = r.quotes[b];
    return !!top && !!q && q.line === top.line && q.odds === top.odds;
  }
  function ago(s: number): string {
    if (s < 60) return 'just now';
    if (s < 3600) return `${Math.round(s / 60)} min ago`;
    return `${Math.round(s / 3600)} h ago`;
  }
  /** Whole-dollar stakes, and what is left whichever side lands. */
  function split(a: PickPrices['arbs'] extends (infer T)[] | null ? T : never, total: number) {
    const over = Math.round((total * a.over_stake_pct) / 100);
    const under = Math.round(total - over);
    const pays = (s: number, o: number) => s * (1 + (o > 0 ? o / 100 : 100 / -o));
    return { over, under, profit: Math.min(pays(over, a.over.odds), pays(under, a.under.odds)) - over - under };
  }
</script>

{#if data?.configured && (rows.length > 0 || data.can_check)}
  <section class="card overflow-hidden p-0">
    <div class="px-5 py-4 border-b border-border flex items-center gap-x-4 gap-y-2 flex-wrap">
      <h2 class="text-sm font-semibold text-slate-300 uppercase tracking-wider">Best price on our picks</h2>
      <span class="text-xs text-slate-500">
        {#if data.age_seconds != null}
          Checked {ago(data.age_seconds)}{priced > 0
            ? ` · ${beaten} of ${priced} better somewhere else` : ''}
        {:else}
          Not checked yet
        {/if}
      </span>
      {#if data.can_check}
        <div class="ml-auto flex items-center gap-3">
          {#if data.credits_left != null}
            <span class="text-xs text-slate-500 tabular-nums">{data.credits_left} credits left</span>
          {/if}
          <button
            class="px-3 py-1.5 rounded-lg text-sm font-medium bg-indigo-600 text-white hover:bg-indigo-500 disabled:opacity-50"
            on:click={check} disabled={checking || data.cost === 0}
          >{checking ? 'Checking…' : data.cost ? `Check prices (${data.cost} credits)` : 'No picks to check'}</button>
        </div>
      {/if}
    </div>

    {#if error || data.error}
      <p class="px-5 py-3 text-sm text-amber-300 border-b border-border/50">{error || data.error}</p>
    {/if}

    {#if priced > 0}
      <div class="overflow-x-auto">
        <table class="w-full text-xs sm:text-sm">
          <thead>
            <tr class="border-b border-border text-[10px] sm:text-xs font-medium text-slate-400 uppercase sm:tracking-wider">
              <th class="text-left px-3 sm:px-5 py-3">Pick</th>
              {#each books as b}<th class="text-right px-1.5 sm:px-3 py-3 sm:whitespace-nowrap">{name(b)}</th>{/each}
              <th class="hidden sm:table-cell text-left px-5 py-3">Game</th>
            </tr>
          </thead>
          <tbody>
            {#each rows as r (r.key + r.market)}
              <tr class="border-b border-border/50">
                <td class="px-3 sm:px-5 py-2.5 sm:whitespace-nowrap">
                  <span class="block sm:inline text-slate-100 font-medium">{r.player}</span>
                  <span class={r.side === 'OVER' ? 'text-emerald-400' : 'text-sky-400'}>
                    {r.side === 'OVER' ? 'over' : 'under'} {r.line}</span>
                  <span class="text-slate-400">{label(r.market)}</span>
                </td>
                {#each books as b}
                  {@const q = r.quotes[b]}
                  <td class="px-1.5 sm:px-3 py-2.5 text-right tabular-nums sm:whitespace-nowrap
                             {wins(r, b) ? 'text-emerald-300 font-semibold' : 'text-slate-300'}">
                    {#if q}
                      {#if q.line !== r.line}<span class="block sm:inline text-amber-300/90">{q.line}</span>{/if}
                      {fmtOdds(q.odds)}
                    {:else}<span class="text-slate-600">—</span>{/if}
                  </td>
                {/each}
                <td class="hidden sm:table-cell px-5 py-2.5 text-xs text-slate-500 whitespace-nowrap">
                  {shortEvent(r.event)} · {fmtKickoff(r.start)}</td>
              </tr>
            {/each}
          </tbody>
        </table>
      </div>
      <p class="px-5 py-3 text-xs text-slate-500">
        Green beats FanDuel. A number in amber means that book has a different line from our pick.
      </p>
    {/if}

    {#if data.arbs}
      <div class="px-5 py-4 border-t border-border space-y-3 text-sm">
        <div class="flex items-center gap-3 flex-wrap">
          <h3 class="font-medium text-slate-200">Arbitrage</h3>
          {#if data.arbs.length}
            <label class="ml-auto flex items-center gap-2 text-xs text-slate-400">
              Total to bet $
              <input type="number" min="10" step="10" bind:value={stake}
                class="w-24 px-2 py-1 rounded-lg bg-surface-700 border border-border text-slate-200" />
            </label>
          {/if}
        </div>
        {#if data.arbs.length}
          <ul class="space-y-3">
            {#each data.arbs as a (a.player + a.market)}
              {@const s = split(a, stake || 0)}
              <li class="space-y-0.5">
                <div class="text-slate-100">{a.player}, {label(a.market)}
                  <span class="text-emerald-300 tabular-nums">+{a.return_pct.toFixed(1)}%</span>
                  <span class="text-xs text-slate-500">{shortEvent(a.event)}</span></div>
                <div class="text-slate-400 tabular-nums">
                  ${s.over} on over {a.over.line} at {name(a.over.book)} ({fmtOdds(a.over.odds)}),
                  ${s.under} on under {a.under.line} at {name(a.under.book)} ({fmtOdds(a.under.odds)}):
                  at least ${s.profit.toFixed(2)} profit
                </div>
              </li>
            {/each}
          </ul>
          <p class="text-xs text-amber-200/80">
            Open both bet slips and confirm both prices before placing either. If one moves after
            you've placed the other, you're left with an ordinary bet.
          </p>
        {:else}
          <p class="text-slate-500">None in the {data.props_compared} props compared.</p>
        {/if}
      </div>
    {:else if data.age_seconds != null}
      <p class="px-5 py-3 border-t border-border text-xs text-slate-500">
        Arbitrage only shows for 10 minutes after a check, because prices move.
      </p>
    {/if}
  </section>
{/if}
