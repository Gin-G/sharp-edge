<script lang="ts">
  import { nflWeek } from '$lib/nflScreen';
  import type { NflScreen } from '$lib/types';

  export let data: NflScreen;
</script>

{#if data.season_over}
  <div class="card text-sm text-slate-300">
    The {data.season} season is over. The board returns with week 1 lines.
    <a href="/nfl/record" class="text-indigo-300 hover:text-indigo-200">See how the season went</a>
  </div>
{:else if data.awaiting_projections}
  <div class="card text-sm text-slate-300">
    {nflWeek(data.week)} player projections land Tuesday night. Game lines are up as soon as FanDuel posts them.
  </div>
{/if}
