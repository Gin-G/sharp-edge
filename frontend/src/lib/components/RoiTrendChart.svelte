<script lang="ts">
  import type { CalendarDay } from '$lib/types';

  export let data: CalendarDay[] = [];
  export let loading = false;

  const W = 760;
  const H = 180;
  const PAD = { top: 16, right: 16, bottom: 36, left: 56 };
  const CW = W - PAD.left - PAD.right;
  const CH = H - PAD.top - PAD.bottom;

  /** The same book arrives under different names from a sync and an import. */
  function bookName(raw: string | undefined): string {
    const s = raw ?? '';
    if (/fan\s*duel/i.test(s)) return 'FanDuel';
    if (/draft\s*kings/i.test(s)) return 'DraftKings';
    return s.replace(/\s*sportsbook$/i, '') || 'Other';
  }

  const TOTAL = 'All books';
  const COLORS: Record<string, string> = {
    [TOTAL]: '#e2e8f0', FanDuel: '#38bdf8', DraftKings: '#fb923c',
  };
  const SPARE = ['#a78bfa', '#f472b6', '#facc15', '#2dd4bf'];

  $: days = [...new Set(data.map((d) => d.day))].sort();
  $: books = [...new Set(data.map((d) => bookName(d.sportsbook)))].sort();

  // Every line runs over the same days, flat where that book had no bets, so
  // they can be read against each other.
  $: lines = (() => {
    const names = books.length > 1 ? [TOTAL, ...books] : [TOTAL];
    let spare = 0;
    return names.map((name) => {
      const byDay = new Map<string, number>();
      for (const d of data) {
        if (name !== TOTAL && bookName(d.sportsbook) !== name) continue;
        byDay.set(d.day, (byDay.get(d.day) ?? 0) + d.net_profit);
      }
      let sum = 0;
      const values = days.map((day) => (sum += byDay.get(day) ?? 0));
      return { name, values, total: sum, color: COLORS[name] ?? SPARE[spare++ % SPARE.length] };
    });
  })();

  let hidden: string[] = [];
  function toggle(name: string) {
    hidden = hidden.includes(name) ? hidden.filter((n) => n !== name) : [...hidden, name];
  }
  $: shown = lines.filter((l) => !hidden.includes(l.name));
  // One line keeps the shading above and below zero; several would muddy it.
  $: solo = shown.length === 1 ? shown[0] : null;

  $: all = shown.flatMap((l) => l.values);
  $: minVal = Math.min(0, ...all);
  $: maxVal = Math.max(0, ...all);
  $: range = maxVal - minVal || 1;

  function xScale(i: number): number {
    return PAD.left + (i / Math.max(days.length - 1, 1)) * CW;
  }
  function yScale(v: number): number {
    return PAD.top + CH - ((v - minVal) / range) * CH;
  }

  // The scales are named here so these recompute when the range changes.
  $: zeroY = ((_r) => yScale(0))([minVal, range]);
  $: paths = ((_r) => shown.map((l) => ({
    ...l,
    d: l.values.map((v, i) => `${i === 0 ? 'M' : 'L'} ${xScale(i)} ${yScale(v)}`).join(' '),
  })))([minVal, range, days]);
  $: area = solo && paths.length
    ? `${paths[0].d} L ${xScale(days.length - 1)} ${zeroY} L ${xScale(0)} ${zeroY} Z`
    : '';

  // Month label ticks — one label per month
  $: monthTicks = (() => {
    const seen = new Set<string>();
    return days
      .map((day, i) => {
        const ym = day.slice(0, 7);
        if (seen.has(ym)) return null;
        seen.add(ym);
        const label = new Date(day + 'T00:00:00').toLocaleString('en-US', { month: 'short' });
        return { x: xScale(i), label };
      })
      .filter(Boolean) as { x: number; label: string }[];
  })();

  // Y-axis ticks
  $: yTicks = ((_r) => [minVal, 0, maxVal]
    .filter((v, i, arr) => arr.indexOf(v) === i)
    .map((v) => ({ v, y: yScale(v) })))([minVal, range]);

  function fmt(v: number): string {
    return (v >= 0 ? '+$' : '-$') + Math.abs(v).toFixed(0);
  }
</script>

<div class="card">
  <div class="flex items-center justify-between mb-4">
    <h2 class="text-sm font-semibold text-slate-300 uppercase tracking-wider">Cumulative P/L</h2>
    {#if days.length}
      <span class="text-xs text-slate-500">{days.length} days</span>
    {/if}
  </div>

  {#if !loading && lines.length > 1}
    <div class="flex flex-wrap gap-2 mb-4" role="group" aria-label="Books on the chart">
      {#each lines as l (l.name)}
        {@const on = !hidden.includes(l.name)}
        <button
          class="inline-flex items-center gap-2 px-3 py-1.5 rounded-lg border text-xs font-medium transition-colors
                 {on ? 'border-border bg-surface-700 text-slate-200' : 'border-border/50 text-slate-500 hover:text-slate-300'}"
          aria-pressed={on}
          on:click={() => toggle(l.name)}
        >
          <span class="w-2.5 h-2.5 rounded-full border" style="border-color:{l.color};background:{on ? l.color : 'transparent'}"></span>
          {l.name}
          <span class="tabular-nums {on ? 'text-slate-400' : ''}">{fmt(l.total)}</span>
        </button>
      {/each}
    </div>
  {/if}

  {#if loading}
    <div class="h-[180px] bg-surface-800 rounded-lg animate-pulse"></div>
  {:else if !days.length || !shown.length}
    <div class="h-[180px] flex items-center justify-center text-slate-500 text-sm">
      {days.length ? 'Pick a book to show.' : 'No data'}
    </div>
  {:else}
    <svg
      viewBox="0 0 {W} {H}"
      class="w-full"
      aria-label="Cumulative P/L over time"
    >
      <defs>
        <linearGradient id="grad-pos" x1="0" y1="0" x2="0" y2="1">
          <stop offset="0%" stop-color="#34d399" stop-opacity="0.35"/>
          <stop offset="100%" stop-color="#34d399" stop-opacity="0.02"/>
        </linearGradient>
        <linearGradient id="grad-neg" x1="0" y1="1" x2="0" y2="0">
          <stop offset="0%" stop-color="#f87171" stop-opacity="0.35"/>
          <stop offset="100%" stop-color="#f87171" stop-opacity="0.02"/>
        </linearGradient>
        <clipPath id="clip-above">
          <rect x={PAD.left} y={PAD.top} width={CW} height={zeroY - PAD.top}/>
        </clipPath>
        <clipPath id="clip-below">
          <rect x={PAD.left} y={zeroY} width={CW} height={PAD.top + CH - zeroY}/>
        </clipPath>
      </defs>

      <!-- Grid lines -->
      {#each yTicks as { v, y }}
        <line
          x1={PAD.left} x2={PAD.left + CW}
          y1={y} y2={y}
          stroke={v === 0 ? '#475569' : '#1e2a3a'}
          stroke-width={v === 0 ? 1 : 0.5}
          stroke-dasharray={v === 0 ? '' : '4 4'}
        />
        <text
          x={PAD.left - 6} y={y}
          text-anchor="end" dominant-baseline="middle"
          class="fill-slate-500 text-[10px]"
          font-size="10"
        >{fmt(v)}</text>
      {/each}

      {#if area}
        <path d={area} fill="url(#grad-pos)" clip-path="url(#clip-above)"/>
        <path d={area} fill="url(#grad-neg)" clip-path="url(#clip-below)"/>
      {/if}

      {#each paths as p (p.name)}
        <path
          d={p.d}
          fill="none"
          stroke={p.color}
          stroke-width="2"
          stroke-linejoin="round"
          stroke-linecap="round"
        />
      {/each}

      <!-- Month labels -->
      {#each monthTicks as tick}
        <text
          x={tick.x} y={H - 6}
          text-anchor="middle"
          class="fill-slate-500"
          font-size="10"
        >{tick.label}</text>
      {/each}
    </svg>
  {/if}
</div>
