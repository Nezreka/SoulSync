/**
 * a playlist kept out of the library (#3121, core/playlists/apart.py): what it
 * downloads gets a folder of its own, plays from the playlist, and comes into
 * the library once it's liked or added.
 */

import { formatBytes } from '@/features/help/format';
import { t as i18nT } from '@/i18n';

export interface ApartState {
  on: boolean;
  /** why this playlist can't be one */
  refused: string | null;
  songs: number;
  bytes: number;
}

export async function fetchApart(playlistId: number | string): Promise<ApartState | null> {
  try {
    const res = await fetch(`/api/mirrored-playlists/${playlistId}/apart`);
    if (!res.ok) return null;
    return (await res.json()) as ApartState;
  } catch {
    return null;
  }
}

/** what it holds right now, null when that is nothing */
export function apartLine(state: ApartState | null): string | null {
  if (!state?.songs) return null;
  return i18nT('sync.apart.holds', {
    defaultValue: '{{count}} songs kept apart, {{size}}',
    count: state.songs,
    size: formatBytes(state.bytes),
  });
}
