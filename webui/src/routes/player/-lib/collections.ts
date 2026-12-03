/**
 * collection studio shelves as cards. the server already orders them the way
 * home wants (pinned, then franchises, charts, studios and the rest in turn),
 * so home shows the first few and the collections page shows every one.
 */

import type { StudioCollection } from '../-player.api';
import type { CatalogMovie, CatalogShow } from '../-player.types';
import type { RailCard } from './rails';

import { remoteImage } from './images';

/** how many shelves the home row shows before "see all" */
export const HOME_COLLECTIONS = 30;

/** the server's groups, in the order the collections page lists them */
export const COLLECTION_GROUPS: { id: string; title: string }[] = [
  { id: 'franchise', title: 'Franchises' },
  { id: 'chart', title: 'Charts' },
  { id: 'studio', title: 'Studios' },
  { id: 'network', title: 'Networks' },
  { id: 'theme', title: 'Seasons and themes' },
  { id: 'list', title: 'Lists' },
  { id: 'people', title: 'Directors and people' },
  { id: 'other', title: 'More collections' },
];

/** one card per shelf with something this profile can see, in the server's order */
export function studioCollectionCards(
  collections: readonly StudioCollection[],
  movies: readonly CatalogMovie[] | undefined,
  shows: readonly CatalogShow[] | undefined,
): (RailCard & { group: string; pinned: boolean })[] {
  const movieSet = new Set((movies ?? []).map((m) => m.id));
  const showSet = new Set((shows ?? []).map((x) => x.id));
  const out: (RailCard & { group: string; pinned: boolean })[] = [];
  for (const c of collections) {
    const visible = c.members.filter((id) =>
      c.media_type === 'movie' ? movieSet.has(id) : showSet.has(id),
    );
    if (!visible.length) continue;
    const fallbackPoster = `/api/video/poster/${c.media_type === 'movie' ? 'movie' : 'show'}/${visible[0]}?w=342`;
    const rawPoster =
      c.poster && c.poster.startsWith('/api/video/collections/')
        ? `/api/player/collections/${c.poster.slice('/api/video/collections/'.length)}`
        : c.poster;
    out.push({
      key: `studio-col:${c.id}`,
      title: c.name,
      subtitle: `${visible.length} ${visible.length === 1 ? 'title' : 'titles'}`,
      art: remoteImage(rawPoster ?? c.member_posters?.[0] ?? fallbackPoster),
      href: `/player/collections/${c.id}`,
      shape: 'poster',
      badge: c.pinned ? 'Pinned' : undefined,
      group: c.group ?? 'other',
      pinned: !!c.pinned,
    });
  }
  return out;
}
