/** Who is signed in. Loaded once by the root layout; signing in or out is a
 * full page load, which also empties the module caches so one account's data
 * can't linger on screen for the next. */
import { writable } from 'svelte/store';
import { getMe, signOut as postSignOut, googleLoginUrl } from './api';
import { claudeKey } from './claudeKey';
import type { Me } from './types';

/** null until the first answer arrives. */
export const session = writable<Me | null>(null);

export async function loadSession(): Promise<void> {
  try {
    session.set(await getMe());
  } catch {
    // Backend unreachable: let the page load and report that itself.
    session.set({ google_enabled: false, user: null, is_owner: false });
  }
}

export function signIn(): void {
  window.location.href = googleLoginUrl(window.location.pathname);
}

export async function signOut(): Promise<void> {
  await postSignOut();
  claudeKey.set('');
  window.location.href = '/';
}
