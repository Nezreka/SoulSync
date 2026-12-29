/**
 * songs a playlist keeps out of the library (core/playlists/apart.py). they're
 * on this server and play like any other, in no list and no statistics, until
 * somebody adds one.
 */

import { apiClient } from '@/app/api-client';

const SONG = /^apart:(\d+)$/;

export const apartSongId = (n: number) => `apart:${n}`;

export function apartSongOf(id: string): number | null {
  const m = SONG.exec(id);
  return m ? Number(m[1]) : null;
}

/** into the library, one after the other in the background. says how many come */
export async function keepApartSongs(
  what: { songs: number[] } | { playlist_id: number },
): Promise<number> {
  const said = await apiClient
    .post('player/music/apart/keep', { json: what })
    .json<{ coming?: number }>();
  return said.coming ?? 0;
}
