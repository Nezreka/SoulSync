/**
 * collection studio shelves as cards. the server already orders them the way
 * home wants (pinned, then franchises, charts, studios and the rest in turn),
 * so home shows the first few and the collections page shows every one.
 */

import type { StudioCollection } from '../-player.api';
import type { CatalogMovie, CatalogShow } from '../-player.types';
import type { RailCard } from './rails';

import { remoteImage } from './images';
import { movieCard, showCard } from './rails';

/** a collection's own home row needs this many titles the profile can see */
export const HOME_ROW_MIN = 3;

/** a home layout row id for one collection: "collection:<id>" */
export const collectionRowId = (id: number) => `collection:${id}`;

export function parseCollectionRow(id: string): number | null {
  const m = /^collection:(\d{1,9})$/.exec(id);
  return m ? Number(m[1]) : null;
}

/** the rows of the collections switched to show on home, keyed by layout row id.
 * posters in the collection's own order (the server saves them that way), only
 * what this profile can see, and none under HOME_ROW_MIN. */
export function homeCollectionRows(
  collections: readonly StudioCollection[],
  movies: readonly CatalogMovie[] | undefined,
  shows: readonly CatalogShow[] | undefined,
): Map<string, { title: string; cards: RailCard[]; more: { to: string } }> {
  const movieById = new Map((movies ?? []).map((m) => [m.id, m]));
  const showById = new Map((shows ?? []).map((x) => [x.id, x]));
  const out = new Map<string, { title: string; cards: RailCard[]; more: { to: string } }>();
  for (const c of collections) {
    if (!c.home) continue;
    const cards: RailCard[] = [];
    for (const id of c.members) {
      if (c.media_type === 'movie') {
        const m = movieById.get(id);
        if (m) cards.push(movieCard(m));
      } else {
        const x = showById.get(id);
        if (x) cards.push(showCard(x));
      }
    }
    if (cards.length < HOME_ROW_MIN) continue;
    out.set(collectionRowId(c.id), {
      title: c.home_title || c.name,
      cards,
      more: { to: `/player/collections/${c.id}` },
    });
  }
  return out;
}

/** an admin's quick switches on the collections page: what each menu item
 * sends. an explicit choice also offers going back to the default. */
export function placementActions(
  c: Pick<
    StudioCollection,
    'home' | 'guide' | 'home_explicit' | 'guide_explicit' | 'home_default' | 'guide_default'
  >,
): { label: string; body: { home?: boolean | null; guide?: boolean | null } }[] {
  const onOff = (v?: boolean) => (v ? 'on' : 'off');
  const out: { label: string; body: { home?: boolean | null; guide?: boolean | null } }[] = [
    c.home
      ? { label: 'Take off Home', body: { home: false } }
      : { label: 'Show on Home', body: { home: true } },
    c.guide
      ? { label: 'Take out of the Guide', body: { guide: false } }
      : { label: 'Show in the Guide', body: { guide: true } },
  ];
  if (c.home_explicit)
    out.push({ label: `Home: back to default (${onOff(c.home_default)})`, body: { home: null } });
  if (c.guide_explicit)
    out.push({
      label: `Guide: back to default (${onOff(c.guide_default)})`,
      body: { guide: null },
    });
  return out;
}

/** "On Home · In the Guide", for an admin's card */
export function placementNote(c: Pick<StudioCollection, 'home' | 'guide'>): string {
  return [c.home ? 'On Home' : '', c.guide ? 'In the Guide' : ''].filter(Boolean).join(' · ');
}

/** the collections that are live channels. an older server sends no switch:
 * pinned ones only, the rule the app had */
export function guideCollections<T extends { pinned?: boolean; guide?: boolean }>(
  collections: readonly T[],
): T[] {
  return collections.filter((c) => (c.guide === undefined ? !!c.pinned : c.guide));
}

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
): (RailCard & { group: string; pinned: boolean; collection: StudioCollection })[] {
  const movieSet = new Set((movies ?? []).map((m) => m.id));
  const showSet = new Set((shows ?? []).map((x) => x.id));
  const out: (RailCard & { group: string; pinned: boolean; collection: StudioCollection })[] = [];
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
      collection: c,
    });
  }
  return out;
}
