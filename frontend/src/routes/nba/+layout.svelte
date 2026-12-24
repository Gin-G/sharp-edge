<script lang="ts">
  import ScreenPicker from '$lib/components/ScreenPicker.svelte';

  const screens = [
    { href: '/nba/props', label: 'Props', blurb: "Tonight's picks, and every line against our number" },
    { href: '/nba/lines', label: 'Lines', blurb: 'FanDuel against DraftKings, better price marked' },
    { href: '/nba/record', label: 'Record', blurb: 'Every pick graded, and whether we beat the close' },
  ];
</script>

<div class="space-y-4">
  <ScreenPicker league="NBA" {screens} />
  <slot />
</div>
