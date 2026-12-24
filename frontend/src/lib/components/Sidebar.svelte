<script lang="ts">
  import { page } from '$app/stores';
  import { session, signIn, signOut } from '$lib/session';

  export let onNavigate: () => void = () => {};

  const nav = [
    {
      href: '/',
      label: 'Dashboard',
      icon: `<path stroke-linecap="round" stroke-linejoin="round" d="M3 13.125C3 12.504 3.504 12 4.125 12h2.25c.621 0 1.125.504 1.125 1.125v6.75C7.5 20.496 6.996 21 6.375 21h-2.25A1.125 1.125 0 013 19.875v-6.75zM9.75 8.625c0-.621.504-1.125 1.125-1.125h2.25c.621 0 1.125.504 1.125 1.125v11.25c0 .621-.504 1.125-1.125 1.125h-2.25a1.125 1.125 0 01-1.125-1.125V8.625zM16.5 4.125c0-.621.504-1.125 1.125-1.125h2.25C20.496 3 21 3.504 21 4.125v15.75c0 .621-.504 1.125-1.125 1.125h-2.25a1.125 1.125 0 01-1.125-1.125V4.125z"/>`,
    },
    {
      href: '/calendar',
      label: 'Calendar',
      icon: `<path stroke-linecap="round" stroke-linejoin="round" d="M6.75 3v2.25M17.25 3v2.25M3 18.75V7.5a2.25 2.25 0 012.25-2.25h13.5A2.25 2.25 0 0121 7.5v11.25m-18 0A2.25 2.25 0 005.25 21h13.5A2.25 2.25 0 0021 18.75m-18 0v-7.5A2.25 2.25 0 015.25 9h13.5A2.25 2.25 0 0121 11.25v7.5m-9-6h.008v.008H12v-.008zM12 15h.008v.008H12V15zm0 2.25h.008v.008H12v-.008zM9.75 15h.008v.008H9.75V15zm0 2.25h.008v.008H9.75v-.008zM7.5 15h.008v.008H7.5V15zm0 2.25h.008v.008H7.5v-.008zm6.75-4.5h.008v.008h-.008v-.008zm0 2.25h.008v.008h-.008V15zm0 2.25h.008v.008h-.008v-.008zm2.25-4.5h.008v.008H16.5v-.008zm0 2.25h.008v.008H16.5V15z"/>`,
    },
    {
      href: '/mlb',
      label: 'MLB',
      icon: `<path stroke-linecap="round" stroke-linejoin="round" d="M15.59 14.37a6 6 0 01-5.84 7.38v-4.8m5.84-2.58a14.98 14.98 0 006.16-12.12A14.98 14.98 0 009.631 8.41m5.96 5.96a14.926 14.926 0 01-5.841 2.58m-.119-8.54a6 6 0 00-7.381 5.84h4.8m2.581-5.84a14.927 14.927 0 00-2.58 5.84m2.699 2.7c-.103.021-.207.041-.311.06a15.09 15.09 0 01-2.448-2.448 14.9 14.9 0 01.06-.312m-2.24 2.39a4.493 4.493 0 00-1.757 4.306 4.493 4.493 0 004.306-1.758M16.5 9a1.5 1.5 0 11-3 0 1.5 1.5 0 013 0z"/>`,
    },
    {
      href: '/nfl',
      label: 'NFL',
      icon: `<path stroke-linecap="round" stroke-linejoin="round" d="M3.75 12c0-4.556 3.694-8.25 8.25-8.25s8.25 3.694 8.25 8.25-3.694 8.25-8.25 8.25S3.75 16.556 3.75 12zM9 9l6 6m0-6l-6 6"/><path stroke-linecap="round" stroke-linejoin="round" d="M4.5 7.5c4.5 1.5 10.5 1.5 15 0M4.5 16.5c4.5-1.5 10.5-1.5 15 0"/>`,
    },
    {
      href: '/nba',
      label: 'NBA',
      icon: `<circle cx="12" cy="12" r="8.25"/><path stroke-linecap="round" d="M12 3.75v16.5M3.75 12h16.5M6.2 6.2c3.2 3.2 3.2 8.4 0 11.6M17.8 6.2c-3.2 3.2-3.2 8.4 0 11.6"/>`,
    },
    {
      href: '/chat',
      label: 'Chat',
      icon: `<path stroke-linecap="round" stroke-linejoin="round" d="M8.625 12a.375.375 0 11-.75 0 .375.375 0 01.75 0zm0 0H8.25m4.125 0a.375.375 0 11-.75 0 .375.375 0 01.75 0zm0 0H12m4.125 0a.375.375 0 11-.75 0 .375.375 0 01.75 0zm0 0h-.375M21 12c0 4.556-4.03 8.25-9 8.25a9.764 9.764 0 01-2.555-.337A5.972 5.972 0 015.41 20.97a5.969 5.969 0 01-.474-.065 4.48 4.48 0 00.978-2.025c.09-.457-.133-.901-.467-1.226C3.93 16.178 3 14.189 3 12c0-4.556 4.03-8.25 9-8.25s9 3.694 9 8.25z"/>`,
    },
    {
      href: '/settings',
      label: 'Settings',
      icon: `<path stroke-linecap="round" stroke-linejoin="round" d="M9.594 3.94c.09-.542.56-.94 1.11-.94h2.593c.55 0 1.02.398 1.11.94l.213 1.281c.063.374.313.686.645.87.074.04.147.083.22.127.324.196.72.257 1.075.124l1.217-.456a1.125 1.125 0 011.37.49l1.296 2.247a1.125 1.125 0 01-.26 1.431l-1.003.827c-.293.24-.438.613-.431.992a6.759 6.759 0 010 .255c-.007.378.138.75.43.99l1.005.828c.424.35.534.954.26 1.43l-1.298 2.247a1.125 1.125 0 01-1.369.491l-1.217-.456c-.355-.133-.75-.072-1.076.124a6.57 6.57 0 01-.22.128c-.331.183-.581.495-.644.869l-.213 1.28c-.09.543-.56.941-1.11.941h-2.594c-.55 0-1.02-.398-1.11-.94l-.213-1.281c-.062-.374-.312-.686-.644-.87a6.52 6.52 0 01-.22-.127c-.325-.196-.72-.257-1.076-.124l-1.217.456a1.125 1.125 0 01-1.369-.49l-1.297-2.247a1.125 1.125 0 01.26-1.431l1.004-.827c.292-.24.437-.613.43-.992a6.932 6.932 0 010-.255c.007-.378-.138-.75-.43-.99l-1.004-.828a1.125 1.125 0 01-.26-1.43l1.297-2.247a1.125 1.125 0 011.37-.491l1.216.456c.356.133.751.072 1.076-.124.072-.044.146-.087.22-.128.332-.183.582-.495.644-.869l.214-1.281z"/><path stroke-linecap="round" stroke-linejoin="round" d="M15 12a3 3 0 11-6 0 3 3 0 016 0z"/>`,
    },
  ] as const;

  $: currentPath = $page.url.pathname;
</script>

<nav class="flex flex-col h-full w-64 md:w-56 bg-surface-800 border-r border-border flex-shrink-0">
  <!-- Logo -->
  <div class="px-5 py-5 border-b border-border">
    <div class="flex items-center gap-2.5">
      <div class="w-7 h-7 bg-indigo-600 rounded-lg flex items-center justify-center">
        <svg class="w-4 h-4 text-white" fill="none" viewBox="0 0 24 24">
          <path stroke="currentColor" stroke-linecap="round" stroke-linejoin="round" stroke-width="2"
            d="M2.25 18L9 11.25l4.306 4.307a11.95 11.95 0 015.814-5.519l2.74-1.22m0 0l-5.94-2.28m5.94 2.28l-2.28 5.941"/>
        </svg>
      </div>
      <span class="font-semibold text-white tracking-tight">Sharp Edge</span>
    </div>
  </div>

  <!-- Nav items -->
  <ul class="flex-1 px-3 py-4 space-y-0.5">
    {#each nav as item}
      {@const active = item.href === '/' ? currentPath === '/' : currentPath.startsWith(item.href)}
      <li>
        <a
          href={item.href}
          on:click={onNavigate}
          class="flex items-center gap-3 px-3 py-2.5 rounded-lg text-sm font-medium transition-colors
                 {active
                   ? 'bg-indigo-600/20 text-indigo-300 border border-indigo-600/30'
                   : 'text-slate-400 hover:text-slate-200 hover:bg-surface-600'}"
        >
          <svg class="w-5 h-5 flex-shrink-0" fill="none" stroke="currentColor" stroke-width="1.5" viewBox="0 0 24 24">
            {@html item.icon}
          </svg>
          {item.label}
        </a>
      </li>
    {/each}
  </ul>

  <!-- Footer -->
  <div class="px-5 py-4 border-t border-border space-y-2">
    {#if $session?.user}
      <p class="text-sm text-slate-300 truncate" title={$session.user.email}>
        {$session.user.name ?? $session.user.email ?? 'Signed in'}
      </p>
      <button class="text-xs text-slate-400 hover:text-white" on:click={signOut}>Sign out</button>
    {:else if $session?.google_enabled}
      <button class="text-sm text-indigo-400 hover:text-indigo-300" on:click={signIn}>Sign in with Google</button>
    {/if}
    <p class="text-xs text-slate-500">v0.1.0</p>
  </div>
</nav>
