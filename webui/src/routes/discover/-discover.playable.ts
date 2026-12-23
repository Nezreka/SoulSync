/**
 * The play-now bridge: resolve any mix tracklist against the library and
 * hand the owned rows to the media player.
 *
 * Every discover mix is artist/title pairs from metadata sources. The
 * player's `window.playTrackList` wants library rows with a `file_path` —
 * `/api/discover/resolve-playable` maps one to the other. Playing what you
 * own INSTANTLY, with the missing remainder one click from download, is the
 * page's structural edge over every discovery tool that only downloads.
 */

import { missingSongsNote } from '@/features/playlists/play-playlist';
import { t as i18nT } from '@/i18n';

import { normalizeTrack } from './-discover.helpers';

export interface PlayableResolution {
  rows: Record<string, unknown>[];
  queueRows: Record<string, unknown>[];
  matched: number;
  total: number;
}

export interface PlayablePair {
  artist: string;
  title: string;
  /** the exact library song, when the mix was built from the library */
  library_track_id?: string;
  /** what finds and shows a song that isn't in the library */
  album?: string;
  image_url?: string;
  duration_ms?: number;
}

export function toPlayablePairs(tracks: unknown[]): PlayablePair[] {
  // The fallbacks are translated, so compare against the translated sentinel —
  // and against the English one too: a payload may carry that literal itself.
  const unknownArtist = i18nT('discover.helpers.unknownArtist', {
    defaultValue: 'Unknown Artist',
  });
  const unknownTrack = i18nT('discover.helpers.unknownTrack', { defaultValue: 'Unknown Track' });
  const isUnknownArtist = (value: string) => value === unknownArtist || value === 'Unknown Artist';
  const isUnknownTrack = (value: string) => value === unknownTrack || value === 'Unknown Track';
  return (tracks || []).map((t) => {
    const n = normalizeTrack(t as never);
    // normalizeTrack speaks the pool/spotify shapes (name/artists/track_name);
    // some rows (lastfm radio, plain lists) carry bare title/artist instead -
    // fall back to those before settling for Unknown
    const raw = (t ?? {}) as { title?: string; artist?: string; lib2_track_id?: number | string };
    return {
      artist: isUnknownArtist(n.artist) ? raw.artist || n.artist : n.artist,
      title: isUnknownTrack(n.name) ? raw.title || n.name : n.name,
      ...(raw.lib2_track_id ? { library_track_id: String(raw.lib2_track_id) } : {}),
      ...(n.album ? { album: n.album } : {}),
      ...(n.cover ? { image_url: n.cover } : {}),
      ...(n.durationMs ? { duration_ms: n.durationMs } : {}),
    };
  });
}

export async function resolveMixPlayable(tracks: unknown[]): Promise<PlayableResolution | null> {
  const pairs = toPlayablePairs(tracks);
  if (!pairs.length) return { rows: [], queueRows: [], matched: 0, total: 0 };
  try {
    const response = await fetch('/api/discover/resolve-playable', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ tracks: pairs }),
    });
    const data = (await response.json()) as {
      success?: boolean;
      tracks?: Record<string, unknown>[];
      queue_tracks?: Record<string, unknown>[];
      matched?: number;
      total?: number;
    };
    if (!response.ok || !data?.success) return null;
    return {
      rows: Array.isArray(data.tracks) ? data.tracks : [],
      queueRows: Array.isArray(data.queue_tracks)
        ? data.queue_tracks
        : Array.isArray(data.tracks)
          ? data.tracks
          : [],
      matched: data.matched ?? 0,
      total: data.total ?? 0,
    };
  } catch {
    return null;
  }
}

/**
 * what actually happened when something asked for playback.
 *
 * 'unsupported' is not 'failed'. there is just no player bridge on this page,
 * which is a "not here" the user can't retry. the old code awaited nothing and
 * toasted "Playing all N tracks" whether or not a bridge existed.
 */
export type PlayOutcome = 'played' | 'empty' | 'failed' | 'unsupported' | 'superseded';

let latestIntent = 0;
export function beginPlayIntent() {
  const id = ++latestIntent;
  window.cancelPendingPlayback?.();
  return { isCurrent: () => id === latestIntent };
}
export type PlayIntent = ReturnType<typeof beginPlayIntent>;

/** is the shared media player reachable from here at all? */
export function playerBridgeAvailable(): boolean {
  return typeof window.playTrackList === 'function';
}

/**
 * resolve a tracklist against the library and hand it to the player, awaiting
 * the handoff before claiming anything.
 *
 * the caller writes the toast from what the resolution actually said. nothing
 * here reports a success it didn't see.
 */
async function resolveAndPlay(
  tracks: unknown[],
  contextName: string,
  say: (res: PlayableResolution) => [string, 'success' | 'info'],
  intent: PlayIntent,
  mixKey?: string,
): Promise<PlayOutcome> {
  if (!intent.isCurrent()) return 'superseded';
  if (!playerBridgeAvailable()) {
    window.showToast?.(
      i18nT('discover.playable.playerUnavailable', {
        defaultValue: 'The player is not available on this page',
      }),
      'error',
    );
    return 'unsupported';
  }
  const res = await resolveMixPlayable(tracks);
  if (!intent.isCurrent()) return 'superseded';
  if (res === null) {
    window.showToast?.(
      i18nT('discover.playable.libraryCheckFailed', {
        defaultValue: 'Could not check your library right now',
      }),
      'error',
    );
    return 'failed';
  }
  if (res.queueRows.length === 0) {
    window.showToast?.(
      i18nT('discover.playable.noMetadata', {
        defaultValue: 'This mix has no playable track metadata',
      }),
      'info',
    );
    return 'empty';
  }
  try {
    const result = await window.playTrackList?.(
      // the server hears which mix a song came from: one kept out of your
      // recommendations stays out of them
      mixKey
        ? res.queueRows.map((row) => ({ ...row, play_context: { type: 'mix', id: mixKey } }))
        : res.queueRows,
      contextName,
      intent,
    );
    if (!intent.isCurrent() || result?.status === 'superseded') return 'superseded';
    if (result?.status === 'skipped') {
      // The first track could not play and the queue moved on. That is not a
      // failure, and the player has already said which track it skipped.
      window.showToast?.(
        i18nT('discover.playable.skippedTrack', {
          defaultValue: 'Skipped a track that would not play. Playing the next one.',
        }),
        'info',
      );
      return 'played';
    }
    if (result?.status !== 'played') {
      window.showToast?.(
        i18nT('discover.playable.playbackFailedRetry', {
          defaultValue: 'Playback could not start. Try again.',
        }),
        'error',
      );
      return 'failed';
    }
  } catch {
    if (!intent.isCurrent()) return 'superseded';
    window.showToast?.(
      i18nT('discover.playable.playbackFailed', { defaultValue: 'Playback could not start' }),
      'error',
    );
    return 'failed';
  }
  const [message, level] = say(res);
  window.showToast?.(message, level);
  return 'played';
}

/**
 * resolve and play a whole mix. the shared behaviour behind every play button
 * on the page; the outcome tells the caller whether to close the modal.
 */
export async function playMixNow(
  tracks: unknown[],
  contextName: string,
  intent = beginPlayIntent(),
  mixKey?: string,
): Promise<PlayOutcome> {
  return resolveAndPlay(
    tracks,
    contextName,
    (res) => {
      const missing = Math.max(0, res.total - res.matched);
      return res.matched === res.total
        ? [
            i18nT('discover.playable.playingAll', {
              count: res.matched,
              defaultValue: 'Playing all {{count}} tracks',
            }),
            'success',
          ]
        : [
            `${i18nT('discover.playable.queued', {
              total: res.total,
              defaultValue: 'Queued {{total}} tracks.',
            })} ${missingSongsNote(missing)}`,
            'success',
          ];
    },
    intent,
    mixKey,
  );
}

/**
 * play ONE row out of an open mix.
 *
 * this row button used to say Preview and do nothing. it is full playback
 * through the same bridge, so it says Play, and a row we don't own says that
 * instead of pretending it started.
 */
export async function playTrackNow(
  track: unknown,
  label: string,
  intent = beginPlayIntent(),
  mixKey?: string,
): Promise<PlayOutcome> {
  return resolveAndPlay(
    [track],
    label,
    () => [
      i18nT('discover.playable.playingTrack', { defaultValue: 'Playing {{label}}', label }),
      'success',
    ],
    intent,
    mixKey,
  );
}
