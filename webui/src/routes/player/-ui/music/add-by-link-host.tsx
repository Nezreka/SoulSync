/** the Add by link sheet opened from anywhere with the link already in it: the
 * search box, when a setlist or a drive is pasted there. drawn in the shell */

import { lazy, Suspense, useSyncExternalStore } from 'react';

const AddByLink = lazy(() =>
  import('./followed-playlists').then((x) => ({ default: x.AddByLink })),
);

let link: string | null = null;
const told = new Set<() => void>();

function set(next: string | null) {
  link = next;
  told.forEach((tell) => tell());
}

export const openAddByLink = (url: string) => set(url);

function hear(tell: () => void) {
  told.add(tell);
  return () => void told.delete(tell);
}

export function AddByLinkHost() {
  const url = useSyncExternalStore(hear, () => link);
  if (url === null) return null;
  return (
    <Suspense fallback={null}>
      <AddByLink start={url} onClose={() => set(null)} />
    </Suspense>
  );
}
