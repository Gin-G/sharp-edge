<script lang="ts">
  /** Every recommendation the NFL screens have made, graded.
   *
   *  One unit flat on each, at the FanDuel price recorded before kickoff.
   *  Split at the week the Finding 14 rules shipped, because the record before
   *  it is what those rules were written to fix, and blending the two would
   *  hide whether they did.
   */
  import { onMount } from 'svelte';
  import { session, signIn } from '$lib/session';
  import { getNflRecommendations, getNflPlaced, getNflPaper } from '$lib/api';
  import { fmtOdds, fmtPct, fmtSigned, fmtKickoff, nflWeek } from '$lib/nflScreen';
  import type { NflRecommendations, NflLedgerBucket, NflRecType, NflPlacedRecord, NflPaperRecord, NflPaperLeg } from '$lib/types';

  let data: NflRecommendations | null = null;
  let loading = true;
  let error = '';

  // What you actually bet — recorded from the FanDuel link, never rebuilt.
  let mine: NflPlacedRecord | null = null;

  // The parlay strategies on paper: each one's ticket as shown, every day.
  let paper: NflPaperRecord | null = null;
  let openStrategy: string | null = null;
  const LEG_KIND: Record<string, string> = { rung: 'Receiving legs', rush: 'Rushing legs', td: 'TD legs', ml: 'ML legs', game: 'Spread/total legs' };
  function legText(l: NflPaperLeg): string {
    if (l.market === 'moneyline') return `${l.player} ML`;
    if (l.market === 'anytime_td') return `${l.player} TD`;
    if (l.market === 'alt_spread' || l.market === 'alt_total') return l.player;
    const unit = l.market === 'receptions' ? 'rec' : l.market === 'rushing_yards' ? 'rush yds' : 'rec yds';
    return `${l.player} ${l.threshold ?? l.line}+ ${unit}`;
  }

  onMount(async () => {
    getNflPlaced().then((r) => (mine = r)).catch(() => (mine = null));
    getNflPaper().then((r) => (paper = r)).catch(() => (paper = null));
    try {
      data = await getNflRecommendations();
    } catch (e) {
      error = e instanceof Error ? e.message : String(e);
    } finally {
      loading = false;
    }
  });

  const TYPES: { key: NflRecType; label: string }[] = [
    { key: 'prop', label: 'Props' },
    { key: 'touchdown', label: 'Touchdowns' },
    { key: 'moneyline', label: 'Moneylines' },
    { key: 'parlay', label: 'Alt parlays' },
  ];
  const TYPE_LABEL: Record<NflRecType, string> = { prop: 'Prop', touchdown: 'TD', moneyline: 'ML', parlay: 'Parlay' };

  let era: 'current' | 'before' | 'all' = 'current';
  let type: NflRecType | 'all' = 'all';
  let status: 'all' | 'settled' | 'pending' = 'all';

  $: summary = data ? (era === 'current' ? data.current : era === 'before' ? data.before : data.all_time) : null;
  $: rows = (data?.ledger ?? []).filter((e) =>
    (era === 'all' || (era === 'current') === e.current_rules) &&
    (type === 'all' || e.type === type) &&
    (status === 'all' || (status === 'pending') === !e.result));
  $: weeks = (data?.by_week ?? []).filter((w) =>
    era === 'all' || (era === 'current') === w.current_rules);
  $: since = data ? `week ${data.rules_since.week}, ${data.rules_since.season}` : '';

  function rec(b: NflLedgerBucket | undefined): string {
    if (!b) return '—';
    return `${b.wins}-${b.losses}${b.pushes ? `-${b.pushes}` : ''}`;
  }
  const units = (v: number | null | undefined) => (v == null ? '—' : `${fmtSigned(v, 2)}u`);
  const roi = (v: number | null | undefined) => (v == null ? '—' : `${fmtSigned(v)}%`);
  function tone(v: number | null | undefined): string {
    if (v == null || v === 0) return 'text-slate-400';
    return v > 0 ? 'text-emerald-400' : 'text-red-400';
  }
  function resultClass(r: string | null): string {
    if (r === 'WIN') return 'bg-emerald-600/20 text-emerald-300 border-emerald-600/30';
    if (r === 'LOSS') return 'bg-rose-600/20 text-rose-300 border-rose-600/30';
    if (r === 'PUSH' || r === 'VOID') return 'bg-surface-600 text-slate-400 border-border';
    return 'bg-surface-600/40 text-slate-500 border-border';
  }
  const actual = (v: number | string | null) =>
    v == null ? '' : typeof v === 'number' ? `${Number.isInteger(v) ? v : v.toFixed(1)}` : v;

  const btn = (on: boolean) =>
    `px-2.5 py-1 rounded text-xs font-medium ${on ? 'bg-indigo-600 text-white' : 'bg-surface-700 text-slate-400 hover:bg-surface-600'}`;
</script>

<svelte:head><title>NFL Record — Sharp Edge</title></svelte:head>

<div class="space-y-6">
  <div class="flex items-center justify-between flex-wrap gap-3">
    <p class="text-sm text-slate-400">
      Every recommendation at the FanDuel price recorded before kickoff: one unit each, alt parlays at their own stake.
    </p>
    <div class="flex gap-1">
      <button class={btn(era === 'current')} on:click={() => (era = 'current')}>Current rules</button>
      <button class={btn(era === 'before')} on:click={() => (era = 'before')}>Before</button>
      <button class={btn(era === 'all')} on:click={() => (era = 'all')}>All time</button>
    </div>
  </div>

  {#if error}
    <div class="card border-red-800 bg-red-950/30 text-red-300 text-sm">{error}</div>
  {/if}

  {#if loading}
    <div class="card text-slate-400 text-sm">Loading record…</div>
  {:else if data && summary}
    <p class="text-xs text-slate-500 -mt-3">
      {#if era === 'current'}Since {since}: edge cap, no rushing yards, touchdown and moneyline picks.
      {:else if era === 'before'}Before {since} — the record the current rules were written to fix.
      {:else}Everything recorded, both rule sets together.{/if}
    </p>

    <!-- Your bets, separate from the model's record. -->
    <section class="card p-0 overflow-hidden">
      <div class="px-5 py-3 border-b border-border flex items-baseline justify-between flex-wrap gap-2">
        <h2 class="text-sm font-semibold text-slate-300 uppercase tracking-wider">My bets</h2>
        {#if mine && mine.bets.length}
          <span class="text-sm tabular-nums text-slate-300">
            {rec(mine.summary)} · <span class={tone(mine.summary.units)}>{units(mine.summary.units)}</span>
            on {mine.summary.staked ?? 0}u settled · <span class={tone(mine.summary.roi)}>{roi(mine.summary.roi)}</span>
            {#if mine.summary.pending}<span class="text-xs text-slate-500"> · {mine.summary.pending} pending</span>{/if}
          </span>
        {/if}
      </div>
      {#if $session?.google_enabled && !$session.user}
        <div class="px-5 py-4 text-sm text-slate-500">
          <button class="text-indigo-400 hover:text-indigo-300" on:click={signIn}>Sign in with Google</button>
          to see the bets you placed.
        </div>
      {:else if !mine || mine.bets.length === 0}
        <div class="px-5 py-4 text-sm text-slate-500">No placed bets yet. Opening a ticket on FanDuel from the Alt parlays tab records it here.</div>
      {:else}
        <table class="w-full text-sm tabular-nums">
          <tbody>
            {#each mine.bets as b (b.id)}
              <tr class="border-t border-border/40 align-top">
                <td class="px-5 py-2 text-slate-500">Wk {b.week}</td>
                <td class="px-2 py-2">
                  <div class="text-slate-200">{b.label ?? 'Parlay'}</div>
                  <div class="text-xs text-slate-500">{b.legs.map((l) => `${l.player} ${l.threshold ?? l.line}${l.threshold ? '+' : ''}`).join(' · ')}</div>
                </td>
                <td class="px-2 py-2 text-right text-slate-300">{fmtOdds(b.odds)}</td>
                <td class="px-2 py-2"><span class="text-xs px-1.5 py-0.5 rounded border {resultClass(b.result)}">{b.result ?? 'PENDING'}</span></td>
                <td class="px-5 py-2 text-right {tone(b.units)}">{b.units == null ? `${b.stake}u` : units(b.units)}</td>
              </tr>
            {/each}
          </tbody>
        </table>
      {/if}
    </section>

    <!-- Strategy lab: every parlay strategy's daily ticket, graded, never bet. -->
    {#if paper}
      <section class="card p-0 overflow-hidden">
        <div class="px-5 py-3 border-b border-border">
          <h2 class="text-sm font-semibold text-slate-300 uppercase tracking-wider">Strategy lab (paper)</h2>
          <p class="text-xs text-slate-500 mt-1">
            Each strategy's ticket as the page showed it, one per day, graded when every leg is in. Nothing here is bet.
            The same ticket on several days counts several times, so the leg hit rate (against what the model claimed) is the steadier number.
          </p>
        </div>
        <div class="overflow-x-auto">
          <table class="w-full text-sm tabular-nums">
            <thead><tr class="text-xs text-slate-500 uppercase tracking-wider">
              <th class="text-left px-5 py-2 font-medium">Strategy</th>
              <th class="text-right px-2 py-2 font-medium">Tickets</th>
              <th class="text-right px-2 py-2 font-medium">Record</th>
              <th class="text-right px-2 py-2 font-medium">Units</th>
              <th class="text-right px-2 py-2 font-medium">ROI</th>
              <th class="text-left px-5 py-2 font-medium">Legs hit (model claimed)</th>
            </tr></thead>
            <tbody>
              {#each paper.strategies as st (st.strategy)}
                <tr class="border-t border-border/40 cursor-pointer hover:bg-surface-700/40"
                    on:click={() => (openStrategy = openStrategy === st.strategy ? null : st.strategy)}>
                  <td class="px-5 py-2 text-slate-200">{openStrategy === st.strategy ? '▾' : '▸'} {st.label}
                    <span class="text-xs text-slate-500"> · {st.stake}u</span></td>
                  <td class="px-2 py-2 text-right text-slate-400">{st.summary.bets}
                    {#if st.summary.pending}<span class="text-xs text-slate-500"> ({st.summary.pending} pending)</span>{/if}</td>
                  <td class="px-2 py-2 text-right text-slate-200">{rec(st.summary)}</td>
                  <td class="px-2 py-2 text-right {tone(st.summary.units)}">{units(st.summary.units)}</td>
                  <td class="px-2 py-2 text-right {tone(st.summary.roi)}">{roi(st.summary.roi)}</td>
                  <td class="px-5 py-2 text-xs text-slate-400">
                    {#each Object.entries(st.legs) as [kind, b]}
                      {#if b.hit_rate != null}
                        <span class="mr-3">{LEG_KIND[kind] ?? kind}: {b.won}/{b.won + b.lost} = {b.hit_rate}% ({b.claimed}%)</span>
                      {/if}
                    {:else}—{/each}
                  </td>
                </tr>
                {#if openStrategy === st.strategy}
                  {#each st.tickets as t (t.day + t.week)}
                    <tr class="border-t border-border/20 bg-surface-800/40 align-top">
                      <td class="px-5 py-2 text-xs text-slate-500">Wk {t.week} · {t.day}</td>
                      <td class="px-2 py-2 text-right text-xs text-slate-400">{t.legs.length} legs</td>
                      <td class="px-2 py-2 text-right text-slate-300">{fmtOdds(t.odds)}</td>
                      <td class="px-2 py-2 text-right {tone(t.units)}">{t.units == null ? '' : units(t.units)}</td>
                      <td class="px-2 py-2"><span class="text-xs px-1.5 py-0.5 rounded border {resultClass(t.result)}">{t.result ?? 'PENDING'}</span></td>
                      <td class="px-5 py-2 text-xs leading-relaxed">
                        {#each t.legs as l}
                          <span class="mr-2 whitespace-nowrap {l.result === 'WIN' ? 'text-emerald-400' : l.result === 'LOSS' ? 'text-rose-400' : 'text-slate-400'}">{l.anchor ? '★ ' : ''}{legText(l)} {fmtOdds(l.odds)}</span>
                        {/each}
                      </td>
                    </tr>
                  {:else}
                    <tr class="border-t border-border/20"><td colspan="6" class="px-5 py-2 text-xs text-slate-500">No tickets yet.</td></tr>
                  {/each}
                {/if}
              {/each}
            </tbody>
          </table>
        </div>
      </section>
    {/if}

    <!-- Headline: record, units, ROI. -->
    <div class="grid gap-3 grid-cols-2 md:grid-cols-4">
      <div class="card py-3">
        <div class="text-xs uppercase tracking-wider text-slate-500">Record</div>
        <div class="text-2xl tabular-nums text-slate-100">{rec(summary.overall)}</div>
        <div class="text-xs text-slate-500">{summary.overall.pending} pending</div>
      </div>
      <div class="card py-3">
        <div class="text-xs uppercase tracking-wider text-slate-500">Hit rate</div>
        <div class="text-2xl tabular-nums text-slate-100">{summary.overall.hit_rate != null ? `${summary.overall.hit_rate}%` : '—'}</div>
        <div class="text-xs text-slate-500">{summary.overall.bets} bets</div>
      </div>
      <div class="card py-3">
        <div class="text-xs uppercase tracking-wider text-slate-500">Units</div>
        <div class="text-2xl tabular-nums {tone(summary.overall.units)}">{units(summary.overall.units)}</div>
        <div class="text-xs text-slate-500">1u flat stake</div>
      </div>
      <div class="card py-3">
        <div class="text-xs uppercase tracking-wider text-slate-500">ROI</div>
        <div class="text-2xl tabular-nums {tone(summary.overall.roi)}">{roi(summary.overall.roi)}</div>
        <div class="text-xs text-slate-500">on {summary.overall.staked ?? 0}u settled</div>
      </div>
    </div>

    <!-- By type and by week. -->
    <div class="grid gap-4 md:grid-cols-2">
      <section class="card p-0 overflow-hidden">
        <h2 class="px-5 py-3 border-b border-border text-sm font-semibold text-slate-300 uppercase tracking-wider">By type</h2>
        <table class="w-full text-sm tabular-nums">
          <thead><tr class="text-xs text-slate-500 uppercase tracking-wider">
            <th class="text-left px-5 py-2 font-medium"></th>
            <th class="text-right px-2 py-2 font-medium">Record</th>
            <th class="text-right px-2 py-2 font-medium">Hit</th>
            <th class="text-right px-2 py-2 font-medium">Units</th>
            <th class="text-right px-5 py-2 font-medium">ROI</th>
          </tr></thead>
          <tbody>
            {#each TYPES as t}
              {@const b = summary.by_type[t.key]}
              <tr class="border-t border-border/40">
                <td class="px-5 py-2 text-slate-300">{t.label}
                  {#if b.pending}<span class="text-xs text-slate-500"> · {b.pending} pending</span>{/if}</td>
                <td class="px-2 py-2 text-right text-slate-200">{rec(b)}</td>
                <td class="px-2 py-2 text-right text-slate-400">{b.hit_rate != null ? `${b.hit_rate}%` : '—'}</td>
                <td class="px-2 py-2 text-right {tone(b.units)}">{units(b.units)}</td>
                <td class="px-5 py-2 text-right {tone(b.roi)}">{roi(b.roi)}</td>
              </tr>
            {/each}
          </tbody>
        </table>
      </section>

      <section class="card p-0 overflow-hidden">
        <h2 class="px-5 py-3 border-b border-border text-sm font-semibold text-slate-300 uppercase tracking-wider">By week</h2>
        {#if weeks.length === 0}
          <div class="px-5 py-4 text-sm text-slate-500">Nothing recorded yet.</div>
        {:else}
          <table class="w-full text-sm tabular-nums">
            <thead><tr class="text-xs text-slate-500 uppercase tracking-wider">
              <th class="text-left px-5 py-2 font-medium"></th>
              <th class="text-right px-2 py-2 font-medium">Record</th>
              <th class="text-right px-2 py-2 font-medium">Units</th>
              <th class="text-right px-5 py-2 font-medium">ROI</th>
            </tr></thead>
            <tbody>
              {#each weeks as w}
                <tr class="border-t border-border/40">
                  <td class="px-5 py-2 text-slate-300">{nflWeek(w.week)}
                    {#if w.pending}<span class="text-xs text-slate-500"> · {w.pending} pending</span>{/if}</td>
                  <td class="px-2 py-2 text-right text-slate-200">{rec(w)}</td>
                  <td class="px-2 py-2 text-right {tone(w.units)}">{units(w.units)}</td>
                  <td class="px-5 py-2 text-right {tone(w.roi)}">{roi(w.roi)}</td>
                </tr>
              {/each}
            </tbody>
          </table>
        {/if}
      </section>
    </div>

    <!-- The ledger itself. -->
    <section class="card p-0 overflow-hidden">
      <div class="px-5 py-3 border-b border-border flex items-center justify-between flex-wrap gap-2">
        <h2 class="text-sm font-semibold text-slate-300 uppercase tracking-wider">Every pick ({rows.length})</h2>
        <div class="flex gap-1 flex-wrap">
          <button class={btn(type === 'all')} on:click={() => (type = 'all')}>All</button>
          {#each TYPES as t}
            <button class={btn(type === t.key)} on:click={() => (type = t.key)}>{t.label}</button>
          {/each}
          <span class="w-2"></span>
          <button class={btn(status === 'all')} on:click={() => (status = 'all')}>Any</button>
          <button class={btn(status === 'settled')} on:click={() => (status = 'settled')}>Settled</button>
          <button class={btn(status === 'pending')} on:click={() => (status = 'pending')}>Pending</button>
        </div>
      </div>
      {#if rows.length === 0}
        <div class="px-5 py-4 text-sm text-slate-500">No picks match.</div>
      {:else}
        <div class="overflow-x-auto">
          <table class="w-full text-sm tabular-nums">
            <thead><tr class="text-xs text-slate-500 uppercase tracking-wider">
              <th class="text-left px-5 py-2 font-medium">Wk</th>
              <th class="text-left px-2 py-2 font-medium">Pick</th>
              <th class="text-right px-2 py-2 font-medium">Odds</th>
              <th class="text-right px-2 py-2 font-medium" title="Our probability when recorded">Ours</th>
              <th class="text-right px-2 py-2 font-medium">Edge</th>
              <th class="text-left px-2 py-2 font-medium">Result</th>
              <th class="text-right px-5 py-2 font-medium">Units</th>
            </tr></thead>
            <tbody>
              {#each rows as e}
                <tr class="border-t border-border/40">
                  <td class="px-5 py-2 text-slate-500">{e.week}</td>
                  <td class="px-2 py-2">
                    <span class="text-[10px] uppercase px-1.5 py-0.5 rounded bg-surface-700 text-slate-400 mr-1.5">{TYPE_LABEL[e.type]}</span>
                    <span class="text-slate-200">{e.pick}</span>
                    {#if !e.result && e.kickoff}<span class="text-xs text-slate-500"> · {fmtKickoff(e.kickoff)}</span>{/if}
                  </td>
                  <td class="px-2 py-2 text-right text-slate-300">{fmtOdds(e.odds)}</td>
                  <td class="px-2 py-2 text-right text-slate-400">{fmtPct(e.model_p, 0)}</td>
                  <td class="px-2 py-2 text-right text-slate-400">{e.edge_pts != null ? fmtSigned(e.edge_pts) : '—'}</td>
                  <td class="px-2 py-2">
                    <span class="text-xs px-1.5 py-0.5 rounded border {resultClass(e.result)}">{e.result ?? 'PENDING'}</span>
                    {#if actual(e.actual)}<span class="text-xs text-slate-500 ml-1">{actual(e.actual)}</span>{/if}
                  </td>
                  <td class="px-5 py-2 text-right {tone(e.units)}">{units(e.units)}</td>
                </tr>
              {/each}
            </tbody>
          </table>
        </div>
      {/if}
    </section>

    <p class="text-xs text-slate-500">
      A pick can change until it locks: props and touchdowns two hours before kickoff, moneylines at kickoff.
      What's recorded is what stood at that moment. Model leans and the parlay card are left out. Leans were never
      recommended, and the card is built from picks already listed here.
    </p>
  {/if}
</div>
