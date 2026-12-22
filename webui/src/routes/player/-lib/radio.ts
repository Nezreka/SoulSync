import { apiClient } from '@/app/api-client';

/**
 * a radio from one song or from an album, an artist or a playlist, and a sonic
 * adventure between two songs (the app's track radio and journey): the
 * server's sonic index picks the songs (/api/player/music/radio and
 * /adventure), only ones this profile may play.
 */
import type { PlayItem } from '../-engine/types';

import { albumArtwork } from './images';

/** one song the server picked, shaped like an artist's top tracks */
export interface RadioTrack {
  track_id: number;
  title: string;
  artist: string;
  duration_ms?: number;
  album_id?: number | null;
  album?: string | null;
  artist_id?: number | null;
}

export interface RadioAnswer {
  /** sonic: songs that sound like it; artist: its artist's songs while the analysis hasn't reached it */
  kind: 'sonic' | 'artist' | 'adventure' | 'none';
  seed?: RadioTrack | null;
  tracks: RadioTrack[];
  /** adventure only: not_playable | not_analysed */
  reason?: string | null;
}

export function radioItem(t: RadioTrack): PlayItem {
  return {
    type: 'track',
    id: String(t.track_id),
    title: t.title,
    subtitle: t.artist,
    artwork: t.album_id ? albumArtwork(t.album_id) : null,
    href: t.album_id ? `/player/music/album/${t.album_id}` : undefined,
    duration: t.duration_ms ? t.duration_ms / 1000 : null,
    parentId: t.album_id ? String(t.album_id) : undefined,
    parentTitle: t.album ?? undefined,
  };
}

/** the queue a radio plays: the seed first (never twice), then its songs */
export function radioQueue(seed: PlayItem, answer: RadioAnswer): PlayItem[] {
  const rest = answer.tracks.filter((t) => String(t.track_id) !== seed.id).map(radioItem);
  // marked, so the engine keeps it going when it runs low
  return [seed, ...rest].map((x) => ({ ...x, radio: true }));
}

/** how many it goes on with at a time, and the most a request says are in the queue */
const MORE = 10;
const KNOWN = 250;
/** a song nobody has listened to yet is analysed first, and the server says when that takes too long */
const PATIENCE = 30_000;

/** what to go on with after `recent` (newest first): songs like those, none of `inQueue` */
export async function moreLike(
  recent: readonly string[],
  inQueue: readonly string[],
): Promise<PlayItem[]> {
  const ids = (xs: readonly string[]) => xs.filter((x) => /^\d+$/.test(x));
  const [from, ...before] = ids(recent);
  if (!from) return [];
  const answer = await apiClient
    .get(`player/music/radio/${from}`, {
      timeout: PATIENCE,
      searchParams: {
        count: MORE,
        recent: before.join(','),
        exclude: ids(inQueue).slice(-KNOWN).join(','),
      },
    })
    .json<RadioAnswer>();
  return answer.tracks.filter((t) => String(t.track_id) !== from).map(radioItem);
}

/** what the toast says */
export function radioWords(answer: RadioAnswer, title: string): string {
  if (answer.kind === 'sonic') return `Sonic radio from ${title}`;
  if (answer.kind === 'artist')
    return `Artist radio from ${title}: the sound of it isn't known yet`;
  return `No radio from ${title} yet`;
}

export function adventureWords(answer: RadioAnswer): string | null {
  if (answer.tracks.length) return null;
  if (answer.reason === 'not_analysed')
    return "The analysis hasn't reached one of those songs yet, try again later";
  if (answer.reason === 'not_playable') return "One of those songs isn't yours to play";
  return 'No way between those two songs';
}

export async function fetchRadio(trackId: string, count = 50): Promise<RadioAnswer> {
  return apiClient
    .get(`player/music/radio/${encodeURIComponent(trackId)}`, {
      timeout: PATIENCE,
      searchParams: { count },
    })
    .json<RadioAnswer>();
}

/** what a radio starts from besides a song */
export interface RadioSet {
  kind: 'album' | 'artist' | 'playlist';
  id: string;
}

/** the album, artist or playlist something leads to, by its page */
export function radioSetOf(href: string | null | undefined): RadioSet | null {
  const at = /\/player\/music\/(album|artist|playlist)\/(\d+)(?:[/?#]|$)/.exec(href ?? '');
  return at ? { kind: at[1] as RadioSet['kind'], id: at[2] } : null;
}

/** its `seed` is the song it opens with, another one each time */
export async function fetchSetRadio(from: RadioSet, count = 50): Promise<RadioAnswer> {
  return apiClient
    .get(`player/music/radio/${from.kind}/${from.id}`, {
      timeout: PATIENCE,
      searchParams: { count },
    })
    .json<RadioAnswer>();
}

/** how long a journey can be, in songs with both ends */
export const ADVENTURE_LENGTHS = [8, 12, 20, 30] as const;

/** `avoid`: the songs between of the ways already shown, for another way there */
export async function fetchAdventure(
  from: string,
  to: string,
  steps = 12,
  avoid: readonly string[] = [],
): Promise<RadioAnswer> {
  return apiClient
    .get('player/music/adventure', {
      timeout: PATIENCE,
      searchParams: { from, to, steps, ...(avoid.length ? { avoid: avoid.join(',') } : {}) },
    })
    .json<RadioAnswer>();
}
