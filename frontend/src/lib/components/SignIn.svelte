<script lang="ts">
  import { page } from '$app/stores';
  import { signIn } from '$lib/session';

  $: failed = $page.url.searchParams.get('signin') === 'failed';
</script>

<div class="card max-w-md mx-auto mt-12 text-center space-y-4">
  <h1 class="text-lg font-semibold text-white">Sign in to see your bets</h1>
  <p class="text-sm text-slate-400">
    Your dashboard, calendar and chat are private to your account.
    The MLB and NFL picks are open to everyone.
  </p>
  {#if failed}
    <p class="text-sm text-red-300">Sign-in didn't finish. Try again.</p>
  {/if}
  <button class="btn-primary" on:click={signIn}>Sign in with Google</button>
  <p class="text-sm">
    <a class="text-indigo-400 hover:text-indigo-300" href="/mlb">MLB picks</a>
    <span class="text-slate-600 mx-2">·</span>
    <a class="text-indigo-400 hover:text-indigo-300" href="/nfl">NFL picks</a>
  </p>
</div>
