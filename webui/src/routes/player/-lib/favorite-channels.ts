/**
 * home's Favorite channels row: what's on the profile's favorite guide
 * channels right now, from GET /api/player/guide/favorites/now (the server
 * windows its own guide over the favorites only, in the profile's order).
 * a channel is drawn as /guide/schedule draws one: programs are rows of
 * `fields`, start and end in seconds after `base_s`, and `now` is the
 * index of the program airing (-1 when none).
 */

import type { RailCard } from './rails';

export const FAVORITES_ROW = 'favorite-channels';

/** [start, end, type, id, detail_id, title, subtitle, art, premiere] */
export type ProgramRow = [
  number,
  number,
  string,
  string,
  number | null,
  string,
  string,
  string | null,
  number,
];

export interface FavoriteChannel {
  id: string;
  number?: number | null;
  name: string;
  art?: string[];
  programs: ProgramRow[];
  now: number;
}

export interface FavoritesNow {
  building?: boolean;
  base_s?: string;
  channels: FavoriteChannel[];
}

/** a card a favorite airing something right now; none for the rest, so no favorites is no row */
export function favoriteChannelCards(answer: FavoritesNow | undefined, nowMs: number): RailCard[] {
  if (!answer || answer.building || !answer.base_s) return [];
  const base = Number(answer.base_s) * 1000;
  const out: RailCard[] = [];
  for (const ch of answer.channels ?? []) {
    const row = ch.programs?.[ch.now];
    if (!row) continue;
    const start = base + row[0] * 1000;
    const end = base + row[1] * 1000;
    const dur = Math.max(1, end - start);
    const title = row[5] || ch.name;
    out.push({
      key: `fav-ch:${ch.id}`,
      title,
      subtitle: `CH ${ch.number ?? ''} · ${ch.name}`,
      art: row[7] ?? ch.art?.[0] ?? null,
      href: '/player/guide?filter=favorites',
      shape: 'wide',
      badge: 'LIVE',
      progress: Math.min(1, Math.max(0, (nowMs - start) / dur)),
    });
  }
  return out;
}
