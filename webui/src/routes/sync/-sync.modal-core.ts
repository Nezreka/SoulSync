/**
 * Shared discovery modal — pure helpers, ported from the modal builder
 * (openYouTubeDiscoveryModal, sync-services.js 9328-9576) and its text
 * generators (getModalDescription/getInitialProgressText, 9930-9959), with the
 * source dispatch driven by the config instead of ten boolean parameters.
 *
 * Knowing fix (live bug #5): the vanilla interpolates currentMusicSourceName,
 * which is declared 'Spotify' and never reassigned — the headers always said
 * Spotify. metadataSourceLabel() asks the live seam instead
 * (window.getMetadataSourceLabel(window.getActiveMetadataSource()), both
 * window-reachable function declarations), falling back to 'Spotify'.
 */

import { t as i18nT } from '@/i18n';

import type { SyncSourceId } from './-sync.sources';
import type { SourcePlaylistState } from './-sync.state';
import type { RawDiscoveryResult } from './-sync.transform';

declare global {
  interface Window {
    getActiveMetadataSource?: () => string;
    getMetadataSourceLabel?: (source: string) => string;
  }
}

/** The live metadata-source display name; 'Spotify' when the seam is absent. */
export function metadataSourceLabel(): string {
  try {
    const source = window.getActiveMetadataSource?.();
    if (source && window.getMetadataSourceLabel) return window.getMetadataSourceLabel(source);
  } catch {
    // fall through to the default
  }
  return 'Spotify';
}

/** The lastfm radio special case is a HASH PREFIX, not a state flag (9356). */
export function isLastfmRadioHash(fakeHash: string): boolean {
  return typeof fakeHash === 'string' && fakeHash.startsWith('lastfm_radio_');
}

/** Modal titles (9358-9368), keyed by source + the lastfm hash special. */
export function modalTitle(source: SyncSourceId, fakeHash: string): string {
  if (source === 'mirrored')
    return i18nT('sync.modalCore.titleMirrored', {
      defaultValue: '🎵 Mirrored Playlist Identification',
    });
  if (isLastfmRadioHash(fakeHash))
    return i18nT('sync.modalCore.titleLastfmRadio', {
      defaultValue: '📻 Last.fm Radio Identification',
    });
  const titles: Record<SyncSourceId, string> = {
    spotify_public: i18nT('sync.modalCore.titleSpotifyPublic', {
      defaultValue: '🎵 Spotify Playlist Identification',
    }),
    itunes_link: i18nT('sync.modalCore.titleItunesLink', {
      defaultValue: '🎵 iTunes Link Identification',
    }),
    deezer: i18nT('sync.modalCore.titleDeezer', {
      defaultValue: '🎵 Deezer Playlist Identification',
    }),
    tidal: i18nT('sync.modalCore.titleTidal', {
      defaultValue: '🎵 Tidal Playlist Identification',
    }),
    qobuz: i18nT('sync.modalCore.titleQobuz', {
      defaultValue: '🎵 Qobuz Playlist Identification',
    }),
    beatport: i18nT('sync.modalCore.titleBeatport', {
      defaultValue: '🎵 Beatport Chart Identification',
    }),
    listenbrainz: i18nT('sync.modalCore.titleListenbrainz', {
      defaultValue: '🎵 ListenBrainz Playlist Identification',
    }),
    youtube: i18nT('sync.modalCore.titleYoutube', {
      defaultValue: '🎵 YouTube Playlist Identification',
    }),
    ytmusic: i18nT('sync.modalCore.titleYtmusic', {
      defaultValue: '🎵 YouTube Music Playlist Identification',
    }),
    mirrored: i18nT('sync.modalCore.titleMirrored', {
      defaultValue: '🎵 Mirrored Playlist Identification',
    }),
  };
  return titles[source];
}

/**
 * The short source label for the table headers (9369-9379). NOTE the vanilla's
 * abbreviations: LB and YT; mirrored capitalises its mirrored_source.
 */
export function modalSourceLabel(
  source: SyncSourceId,
  fakeHash: string,
  mirroredSource?: string,
): string {
  if (source === 'mirrored') {
    return mirroredSource
      ? mirroredSource.charAt(0).toUpperCase() + mirroredSource.slice(1)
      : i18nT('sync.modalCore.sourceFallback', { defaultValue: 'Source' });
  }
  if (isLastfmRadioHash(fakeHash)) return 'Last.fm';
  const labels: Record<SyncSourceId, string> = {
    spotify_public: 'Spotify',
    itunes_link: 'iTunes',
    deezer: 'Deezer',
    tidal: 'Tidal',
    qobuz: 'Qobuz',
    beatport: 'Beatport',
    listenbrainz: i18nT('sync.modalCore.sourceLb', { defaultValue: 'LB' }),
    youtube: i18nT('sync.modalCore.sourceYt', { defaultValue: 'YT' }),
    ytmusic: i18nT('sync.modalCore.sourceYtMusic', { defaultValue: 'YT Music' }),
    mirrored: i18nT('sync.modalCore.sourceFallback', { defaultValue: 'Source' }),
  };
  return labels[source];
}

/** The description's source word (getModalDescription 9931 — 'mirrored' is lowercase). */
export function descriptionSourceWord(source: SyncSourceId, fakeHash: string): string {
  if (source === 'mirrored')
    return i18nT('sync.modalCore.wordMirrored', { defaultValue: 'mirrored' });
  if (isLastfmRadioHash(fakeHash))
    return i18nT('sync.modalCore.wordLastfmRadio', { defaultValue: 'Last.fm Radio' });
  const words: Record<SyncSourceId, string> = {
    spotify_public: 'Spotify',
    itunes_link: 'iTunes',
    deezer: 'Deezer',
    tidal: 'Tidal',
    qobuz: 'Qobuz',
    beatport: 'Beatport',
    listenbrainz: 'ListenBrainz',
    youtube: 'YouTube',
    ytmusic: 'YouTube Music',
    mirrored: i18nT('sync.modalCore.wordMirrored', { defaultValue: 'mirrored' }),
  };
  return words[source];
}

/** getModalDescription's phase switch (9932-9944), metadata label injected. */
export function modalDescription(phase: string, sourceWord: string, metadataLabel: string): string {
  switch (phase) {
    case 'fresh':
      return i18nT('sync.modalCore.descriptionFresh', {
        defaultValue: 'Ready to identify {{source}} tracks with clean {{metadata}} metadata...',
        source: sourceWord,
        metadata: metadataLabel,
      });
    case 'discovered':
    case 'downloading':
    case 'download_complete':
      return i18nT('sync.modalCore.descriptionComplete', {
        defaultValue: 'Identification complete! View the results below.',
      });
    default:
      return i18nT('sync.modalCore.descriptionIdentifying', {
        defaultValue: 'Identifying clean {{metadata}} metadata for {{source}} tracks...',
        metadata: metadataLabel,
        source: sourceWord,
      });
  }
}

/** getInitialProgressText (9946-9958). */
export function initialProgressText(phase: string): string {
  switch (phase) {
    case 'fresh':
      return i18nT('sync.modalCore.initialFresh', {
        defaultValue: 'Click Start Identifying to begin...',
      });
    case 'discovered':
    case 'downloading':
    case 'download_complete':
      return i18nT('sync.modalCore.initialComplete', {
        defaultValue: 'Identification complete!',
      });
    default:
      return i18nT('sync.modalCore.initialStarting', {
        defaultValue: 'Starting identification...',
      });
  }
}

/** The live progress line — "M / T tracks matched (P%)" (updateYouTubeDiscoveryModal 10127). */
export function progressLineText(matches: number, total: number, percent: number): string {
  return i18nT('sync.modalCore.progressLine', {
    defaultValue: '{{matches}} / {{total}} tracks matched ({{percent}}%)',
    matches,
    total,
    percent,
  });
}

/**
 * Why the matched line can read 364 / 364 on a 395 track playlist (#1613):
 * the source never handed some entries over. null when nothing was skipped.
 */
export function skippedNoteText(
  skipped: { videos?: number; unavailable?: number } | undefined,
  sourceLabel: string,
): string | null {
  const unavailable = skipped?.unavailable ?? 0;
  const videos = skipped?.videos ?? 0;
  const parts: string[] = [];
  if (unavailable > 0) {
    parts.push(
      i18nT('sync.modalCore.skippedUnavailable', {
        count: unavailable,
        defaultValue_one:
          "{{count}} track couldn't be loaded from {{source}} (removed or not available in your region)",
        defaultValue_other:
          "{{count}} tracks couldn't be loaded from {{source}} (removed or not available in your region)",
        source: sourceLabel,
      }),
    );
  }
  if (videos > 0)
    parts.push(
      i18nT('sync.modalCore.skippedVideos', {
        count: videos,
        defaultValue_one: '{{count}} video skipped',
        defaultValue_other: '{{count}} videos skipped',
      }),
    );
  return parts.length ? parts.join(' · ') : null;
}

/**
 * Modal-open progress seeding (9512-9527): stored progress, else computed from
 * results/track counts; matches fall back to counting found rows.
 */
export function seededProgress(state: SourcePlaylistState): { progress: number; matches: number } {
  let progress = state.discoveryProgress || 0;
  const trackCount = Array.isArray(state.playlist?.tracks)
    ? (state.playlist.tracks as unknown[]).length
    : 0;
  if (progress === 0 && state.rows.length > 0 && trackCount > 0) {
    progress = Math.min(100, Math.round((state.rows.length / trackCount) * 100));
  }
  const matches =
    state.spotifyMatches || state.rows.filter((r) => r.status_class === 'found').length;
  return { progress, matches };
}

/**
 * The numbers the "M / T tracks matched (P%)" line may print. The percent is
 * derived from matched/total and clamped - it is NOT the discovery-scan
 * percent, which measures how far the WORKER got, not how many tracks
 * matched. Rendering the scan percent in a line labeled "matched" is how a
 * cached mirrored open said "134 / 230 tracks matched (100%)", and an
 * inflated client-side counter is how a fix during discovery printed
 * "105 / 100" (user report, aug 25). Both are capped here at the display.
 */
export function matchLineNumbers(
  matches: number,
  total: number,
): { matches: number; percent: number } {
  if (total <= 0) return { matches, percent: 0 };
  const shown = Math.max(0, Math.min(matches, total));
  return { matches: shown, percent: Math.min(100, Math.round((shown / total) * 100)) };
}

/**
 * The two-format download-track builder from startYouTubeDownloadMissing
 * (10727-10753): spotify_data verbatim when present, else reconstructed from
 * the flat fields with the album coerced to an object for wishlist compat.
 * Rows qualify with spotify_data OR (spotify_track + status_class 'found').
 */
export function buildDownloadTracks(results: RawDiscoveryResult[]): unknown[] {
  return results
    .filter(
      (result) =>
        result.spotify_data ||
        (result.spotify_track &&
          (result.status_class === 'found' ||
            result.status === 'found' ||
            result.status === 'Found' ||
            result.status === '✅ Found')),
    )
    .map((result) => {
      if (result.spotify_data) {
        const sp = result.spotify_data as Record<string, unknown>;
        let hasMissing = false;
        for (const k of ['source', 'provider', 'isrc', 'track_number', 'disc_number'] as const) {
          if (sp[k] === undefined && (result as Record<string, unknown>)[k] !== undefined) {
            hasMissing = true;
            break;
          }
        }
        if (!hasMissing) return result.spotify_data;
        const out = { ...sp };
        for (const k of ['source', 'provider', 'isrc', 'track_number', 'disc_number'] as const) {
          if (out[k] === undefined && (result as Record<string, unknown>)[k] !== undefined) {
            out[k] = (result as Record<string, unknown>)[k];
          }
        }
        return out;
      }
      // A missing album stays missing (empty name). Defaulting it to the
      // literal 'Unknown Album' invents an album the source never named,
      // and anything downstream that reads the payload's album treats
      // the invention as a real name.
      const albumData = (result as { spotify_album?: unknown }).spotify_album || '';
      const albumObject =
        typeof albumData === 'object' && albumData !== null
          ? albumData
          : {
              name: typeof albumData === 'string' ? albumData : '',
              album_type: 'album',
              images: [],
            };
      const resTrack: Record<string, unknown> = {
        id: (result as { spotify_id?: string }).spotify_id || 'unknown',
        name:
          result.spotify_track ||
          i18nT('sync.modalCore.unknownTrack', { defaultValue: 'Unknown Track' }),
        artists: result.spotify_artist
          ? [result.spotify_artist]
          : [i18nT('sync.modalCore.unknownArtist', { defaultValue: 'Unknown Artist' })],
        album: albumObject,
        duration_ms: (result as { duration_ms?: number }).duration_ms ?? 0,
      };
      for (const k of ['source', 'provider', 'isrc', 'track_number', 'disc_number']) {
        if ((result as Record<string, unknown>)[k] !== undefined) {
          resTrack[k] = (result as Record<string, unknown>)[k];
        }
      }
      return resTrack;
    });
}

/**
 * The status cell's words (#1910). The row data keeps the vanilla's '✅ Found'
 * (every found-test above reads it), but on screen "Found" read as "you have
 * this song". It means the song was matched on the metadata source, so it
 * says Identified. Owning it is a separate question, answered at download or
 * sync time.
 */
export function discoveryStatusLabel(row: { status: string; status_class?: string }): string {
  const found =
    row.status_class === 'found' ||
    row.status === '✅ Found' ||
    row.status === 'Found' ||
    row.status === 'found';
  return found
    ? i18nT('sync.modalCore.statusIdentified', { defaultValue: '✅ Identified' })
    : row.status;
}
