/**
 * play, shuffle or queue a whole playlist: yours or a mirror.
 *
 * a playlist row is artist + title, not a file. the same bridge the discover
 * mixes use (/api/discover/resolve-playable) turns the list into player rows:
 * the songs you own play straight away; the rest are found online as they come
 * up, or wait for their download when queue auto-download is on.
 */

import { t as i18nT } from '@/i18n';

export interface PlaylistTrackLike {
  track_name?: string;
  artist_name?: string;
  album_name?: string;
  image_url?: string | null;
  duration_ms?: number | null;
  /** the library check's stamp (JSON text from the mirror, or an object) */
  extra_data?: string | Record<string, unknown> | null;
  library_track_id?: string | number | null;
}

/** the library row the playlist already knows this song is: the check stamps
 *  ``library_track_id`` (a media-server id or a catalogue id) on the row */
export function libraryLinkOf(track: PlaylistTrackLike): string | null {
  if (track.library_track_id != null && String(track.library_track_id).trim()) {
    return String(track.library_track_id).trim();
  }
  let extra: unknown = track.extra_data;
  if (typeof extra === 'string') {
    try {
      extra = JSON.parse(extra);
    } catch {
      return null;
    }
  }
  if (!extra || typeof extra !== 'object') return null;
  const stamp = extra as { in_library?: unknown; library_track_id?: unknown };
  if (stamp.in_library === false) return null;
  const id = stamp.library_track_id;
  return id != null && String(id).trim() ? String(id).trim() : null;
}

/** the server resolves at most this many per call (core/discovery/playable). */
const RESOLVE_CHUNK = 250;

/** the pairs the resolver reads, in playlist order, blanks dropped. */
export function toResolvePairs(tracks: readonly PlaylistTrackLike[]) {
  return tracks
    .map((t) => {
      const link = libraryLinkOf(t);
      return {
        title: String(t.track_name ?? '').trim(),
        artist: String(t.artist_name ?? '').trim(),
        album: String(t.album_name ?? ''),
        image_url: t.image_url ?? null,
        // a song that isn't here is found online by its length too
        ...(t.duration_ms ? { duration_ms: t.duration_ms } : {}),
        // play the file the playlist already matched, not a fresh guess
        ...(link ? { library_track_id: link } : {}),
      };
    })
    .filter((t) => t.title && t.artist);
}

/** fisher-yates, on a copy. `random` is there for the tests. */
export function shuffled<T>(items: readonly T[], random: () => number = Math.random): T[] {
  const out = [...items];
  for (let i = out.length - 1; i > 0; i -= 1) {
    const j = Math.floor(random() * (i + 1));
    [out[i], out[j]] = [out[j], out[i]];
  }
  return out;
}

/** every row ready for the player, in chunks the resolver will take. null
 *  when the library check failed. */
export async function resolvePlaylist(
  tracks: readonly PlaylistTrackLike[],
): Promise<{ rows: Record<string, unknown>[]; owned: number } | null> {
  const pairs = toResolvePairs(tracks);
  const rows: Record<string, unknown>[] = [];
  let owned = 0;
  for (let i = 0; i < pairs.length; i += RESOLVE_CHUNK) {
    // straight to the endpoint, not resolveMixPlayable: that keeps only artist
    // + title, and a row still to download should carry its album and art
    try {
      const response = await fetch('/api/discover/resolve-playable', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ tracks: pairs.slice(i, i + RESOLVE_CHUNK) }),
      });
      const data = (await response.json()) as {
        success?: boolean;
        queue_tracks?: Record<string, unknown>[];
        matched?: number;
      };
      if (!response.ok || !data?.success || !Array.isArray(data.queue_tracks)) return null;
      rows.push(...data.queue_tracks);
      owned += data.matched ?? 0;
    } catch {
      return null;
    }
  }
  return { rows, owned };
}

/** what becomes of the songs you don't have, for "Playing X. ..." */
export function missingSongsNote(count: number): string {
  return window.isQueueAutoDownloadEnabled?.()
    ? i18nT('common.playlists.willDownloadFirst', {
        count,
        defaultValue_one: '{{count}} song will download first',
        defaultValue_other: '{{count}} songs will download first',
      })
    : i18nT('common.playlists.notInLibrary', {
        count,
        defaultValue_one: "{{count}} song isn't in your library",
        defaultValue_other: "{{count}} songs aren't in your library",
      });
}

export type PlaylistPlayMode = 'play' | 'shuffle' | 'queue';

/**
 * play / shuffle / queue a playlist's tracks. says what happened in a toast and
 * returns whether anything reached the player.
 */
/** every row says which playlist it was started from, so the player can tell
 *  the server (a playlist set to "don't count plays" keeps them out) */
export function withPlayContext(
  rows: Record<string, unknown>[],
  playlistId: number | undefined,
): Record<string, unknown>[] {
  if (!playlistId) return rows;
  return rows.map((row) => ({ ...row, play_context: { type: 'playlist', id: playlistId } }));
}

export async function playPlaylist(
  tracks: readonly PlaylistTrackLike[],
  name: string,
  mode: PlaylistPlayMode = 'play',
  playlistId?: number,
): Promise<boolean> {
  if (mode !== 'queue' && typeof window.playTrackList !== 'function') {
    window.showToast?.(
      i18nT('common.playlists.playerUnavailable', {
        defaultValue: 'The player is not available on this page',
      }),
      'error',
    );
    return false;
  }
  if (!toResolvePairs(tracks).length) {
    window.showToast?.(
      i18nT('common.playlists.nothingToPlay', {
        defaultValue: '{{name}} has nothing to play yet',
        name,
      }),
      'info',
    );
    return false;
  }
  const res = await resolvePlaylist(tracks);
  if (!res) {
    window.showToast?.(
      i18nT('common.playlists.libraryCheckFailed', {
        defaultValue: 'Could not check your library right now',
      }),
      'error',
    );
    return false;
  }
  const tagged = withPlayContext(res.rows, playlistId);
  const rows = mode === 'shuffle' ? shuffled(tagged) : tagged;
  const waiting = rows.length - res.owned;
  if (mode === 'queue') {
    if (typeof window.addTracksToQueue === 'function') window.addTracksToQueue(rows);
    else for (const row of rows) window.addToQueue?.(row);
    return true;
  }
  try {
    const result = await window.playTrackList?.(rows, name);
    if (result && typeof result === 'object' && result.status !== 'played') {
      if (result.status === 'superseded') return false;
      if (result.status !== 'skipped') {
        window.showToast?.(
          i18nT('common.playlists.playbackFailedTry', {
            defaultValue: 'Playback could not start. Try again.',
          }),
          'error',
        );
        return false;
      }
    }
  } catch {
    window.showToast?.(
      i18nT('common.playlists.playbackFailed', {
        defaultValue: 'Playback could not start',
      }),
      'error',
    );
    return false;
  }
  window.showToast?.(
    waiting > 0
      ? i18nT('common.playlists.playingWithNote', {
          defaultValue: 'Playing {{name}}. {{note}}',
          name,
          note: missingSongsNote(waiting),
        })
      : i18nT('common.playlists.playing', { defaultValue: 'Playing {{name}}', name }),
    'success',
  );
  return true;
}
