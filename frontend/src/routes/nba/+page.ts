import { redirect } from '@sveltejs/kit';

// /nba is the tab; props are the board it opens on.
export const load = () => {
  throw redirect(307, '/nba/props');
};
