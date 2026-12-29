/**
 * every page is its own file and comes when you go there. once the first one
 * is up and the browser has nothing to do, the other pages of the side you're
 * on are fetched one by one, so going to them is instant and an open tab
 * keeps working while the server updates or the connection drops.
 */

import type { AnyRoute, AnyRouter } from '@tanstack/react-router';

import { somethingPlays } from '@/features/playback/one-at-a-time';

const FIRST_WAIT_MS = 4000;

type Side = 'player' | 'manager';
const sideOf = (path: string): Side => (/^\/player(\/|$)/.test(path) ? 'player' : 'manager');

/** a phone on its data plan, or one that asks to save it, fetches only what it opens */
function countsData(): boolean {
  const net = (navigator as Navigator & { connection?: { saveData?: boolean; type?: string } })
    .connection;
  return !!net?.saveData || net?.type === 'cellular';
}

const idle = () =>
  new Promise<void>((done) => {
    if (typeof window.requestIdleCallback === 'function')
      window.requestIdleCallback(() => done(), { timeout: 3000 });
    else setTimeout(done, 200);
  });

export function fetchOtherPages(router: AnyRouter): void {
  const done = new Set<Side>();
  let busy = false;

  const run = async () => {
    const side = sideOf(router.state.location.pathname);
    if (busy || done.has(side) || countsData()) return;
    busy = true;
    try {
      for (const route of Object.values(router.routesById as Record<string, AnyRoute>)) {
        if (!route.options.component || sideOf(route.fullPath) !== side) continue;
        await idle();
        // the router remembers a page it couldn't fetch, so don't ask in vain
        if (!navigator.onLine) return;
        await router.loadRouteChunk(route);
      }
      done.add(side);
    } finally {
      busy = false;
    }
  };

  const later = () => setTimeout(() => void run(), FIRST_WAIT_MS);
  if (document.readyState === 'complete') later();
  else window.addEventListener('load', later, { once: true });
  router.subscribe('onResolved', () => {
    if (!done.has(sideOf(router.state.location.pathname))) later();
  });
}

/** a file of the page that isn't there: the server was updated since this tab
 *  was opened, or it can't be reached */
export function isMissingFile(error: unknown): boolean {
  const words = error instanceof Error ? error.message : '';
  return /dynamically imported module|module script failed|Unable to preload CSS/i.test(words);
}

/**
 * the router reloads the tab by itself when a page's file is gone. that ends
 * what is playing, and without a connection it leaves an empty tab: then the
 * page says so instead and has a Reload button (router.tsx).
 */
export function installMissingFiles(): void {
  window.addEventListener('vite:preloadError', (event) => {
    const error = (event as Event & { payload?: unknown }).payload;
    if (navigator.onLine && !somethingPlays()) return;
    const words = error instanceof Error ? error.message : '';
    try {
      // the router's own note that it has reloaded for this one before
      sessionStorage.setItem(`tanstack_router_reload:${words}`, '1');
    } catch {
      // a private window keeps nothing
    }
  });
}
