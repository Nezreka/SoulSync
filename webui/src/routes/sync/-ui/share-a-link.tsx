/**
 * the player's Share a link, from the playlists page. its window comes with the
 * player's own styles, so neither is fetched till somebody asks for a link.
 */

import { lazy, Suspense, useSyncExternalStore } from 'react';

import type { ShareLinkAsk } from '@/routes/player/-lib/share-links';

const Host = lazy(() => import('./share-link-host'));

let asked = false;
const listeners = new Set<() => void>();

export async function shareALink(ask: ShareLinkAsk) {
  const { openShareLink } = await import('@/routes/player/-ui/share-link');
  openShareLink(ask);
  asked = true;
  listeners.forEach((l) => l());
}

/** once on the page: two of them would open two windows */
export function ShareALinkHost() {
  const on = useSyncExternalStore(
    (l) => {
      listeners.add(l);
      return () => listeners.delete(l);
    },
    () => asked,
  );
  return on ? (
    <Suspense fallback={null}>
      <Host />
    </Suspense>
  ) : null;
}
