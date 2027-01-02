/**
 * The mirrored-playlist card's pure core (stats-automations.js 500-1061).
 *
 * Mirrored is the odd vertical: its card is NOT the shared archetype
 * (.mirrored-playlist-card, its own DOM) and its phase line is NOT the shared
 * phase map — the colours are inline hex and the vocabulary is its own
 * ("Discovered M/T", "Synced", "Pipeline complete"). Nothing here may reach
 * for -sync.core's phaseText/phaseColor or -ui/source-card.
 *
 * The pipeline phases (pipeline_running / _complete / _error) layer OVER the
 * seven-phase machine: they are synthesised from the row's pipeline_state
 * ONLY when no live per-hash state exists (534-542).
 */

import { t as i18nT } from '@/i18n';

import type { SourceProblem } from '../../features/playlists/source-problem';
import type { ProfileFace } from '../../features/playlists/user-playlists';
import type { MirroredPipelineState } from './-sync.pipeline';
import type { SourceVertical } from './-sync.use-vertical';

import { postRetryFailedDiscovery } from './-sync.api';
import { applyPipelineState } from './-sync.pipeline';

/** The row as /api/mirrored-playlists returns it. */
export interface MirroredPlaylistRow {
  id: number;
  /** the folder of yours it's in (features/playlists/folders) */
  folder_id?: number | null;
  name?: string;
  display_name?: string;
  /** the name it syncs under on the server, when another mirror shares its name */
  sync_name?: string;
  custom_name?: string;
  source?: string;
  source_playlist_id?: string;
  source_ref?: string;
  /** deleted, private or signed out at its service, in words */
  source_problem?: SourceProblem | null;
  description?: string;
  /** The cover shown: the source's poster, or one the user picked. */
  image_url?: string;
  /** the user picked the cover; restore goes back to source_image_url (#2281) */
  custom_cover?: boolean | number;
  /** the source's own poster, kept for restore */
  source_image_url?: string | null;
  /**
   * Up to four distinct album covers borrowed from the playlist's discovered
   * tracks, as a JSON array string. The fallback for the many sources that send
   * no poster at all — see backfill_missing_mirrored_covers.
   */
  cover_tiles?: string | null;
  track_count?: number;
  total_count?: number;
  discovered_count?: number;
  /**
   * Tracks SoulSync actually owns a file for, which is a different and stronger
   * question than `discovered_count`. Discovery only matched a track to a
   * source; this joins against the real `tracks` table by source id or by
   * artist+title (web_server.py's batch status counts). A playlist can be fully
   * discovered and own none of it.
   */
  in_library_count?: number;
  /**
   * How many of this playlist's tracks the sync matcher has ever checked.
   *
   * 0 means nobody has looked, which is NOT "you own none of it" — a playlist
   * that has never synced since the flag existed has no answer either way, and
   * reporting the second when we only know the first is how the previous
   * attempt at this went wrong.
   */
  library_checked_count?: number;
  /** wing it guesses nobody has fixed yet, what the wing it pool lists (#1721) */
  needs_match_count?: number;
  quality_profile_id?: number | null;
  /**
   * Download missing tracks into a playlist-named folder.
   *
   * A per-playlist setting whose ONLY UI was a scheduled card on the Auto-Sync
   * board, so it became unreachable for any playlist that was not scheduled.
   * It belongs with the playlist, not with its cadence.
   */
  organize_by_playlist?: boolean;
  /**
   * rotating (#2039): a song this playlist downloaded is removed once it
   * leaves the playlist. the Expired Download Cleaner does the removing.
   */
  rotating?: boolean;
  /** what it downloads stays out of the library until it's liked or added (#3121) */
  kept_apart?: boolean;
  /**
   * find uncatalogued tracks (#2097): a track no catalog has is searched for
   * by this playlist's own artist and title instead of waiting in the pool.
   */
  allow_uncatalogued?: boolean;
  /**
   * this playlist's own sync mode (#1704). null = the global Settings mode,
   * so an append-only mirror can live next to a Daily Mix that reconciles.
   */
  sync_mode?: 'replace' | 'append' | 'reconcile' | null;
  /**
   * curated (#2506): the mirror is yours to arrange. your own songs and your
   * order stay through a refresh; the source's new songs still come in.
   */
  curated?: boolean;
  /** with curated: a song the source drops stays until you remove it */
  keep_removed?: boolean;
  updated_at?: string;
  mirrored_at?: string;
  pipeline_state?: {
    status?: string;
    progress?: number;
    phase?: string;
    error?: string;
  } | null;
  /** Whether this playlist is a request list (downloads tracks without creating server playlist). */
  is_request_list?: boolean;
  /** Whether fulfilled tracks are automatically removed from Spotify upstream playlist. */
  auto_remove_fulfilled?: boolean;
  /** Upstream playlist ID or reference (e.g. for Spotify back-sync). */
  upstream_playlist_id?: string | null;
  /** "don't count plays from this playlist" */
  private_plays?: boolean;
  /** a My Playlist takes back edits made in music apps (#2561) */
  keep_server_edits?: boolean;
  /** in "Sync all playlists": 0 when left out (identify made the mirror) */
  auto_sync?: boolean | number;
  /** a user playlist of yours: how many people it's shared with */
  member_count?: number | null;
  /** shared with you by someone else: your role on it (absent: it's yours) */
  my_role?: 'owner' | 'editor' | 'viewer' | null;
  /** shared with you: whose it is */
  owner_profile?: ProfileFace | null;
  /** shared with you: your own profile id (leaving takes it off) */
  my_profile_id?: number | null;
  /** you pinned it: it leads your list */
  pinned?: boolean;
  /** its place among the pinned ones, or in the order you dragged; null: none yet */
  position?: number | null;
}

/** Per-source card icon (571-572); anything unlisted gets the clipboard. */
export const MIRRORED_SOURCE_ICONS: Readonly<Record<string, string>> = {
  spotify: '🎵',
  tidal: '🌊',
  youtube: '▶',
  beatport: '🎛',
  file: '📄',
  // newpipe playlists are youtube videos, so they wear youtube's mark
  newpipe: '▶',
  setlistfm: '🎤',
  road_trip: '🚗',
  soundcloud: '☁',
};

export function mirroredSourceIcon(source: string | null | undefined): string {
  return MIRRORED_SOURCE_ICONS[source ?? ''] ?? '📋';
}

/* ── The DETAIL modal's own tables (openMirroredPlaylistModal, 1086-1089) ──── */

/**
 * The detail modal's icon table is NOT the card's. They overlap but neither is
 * a superset: the card (571) knows `file` and not spotify_public/deezer/qobuz;
 * the detail modal knows those three and not `file`. Sharing one table would
 * silently change what either surface shows, so they stay separate — checked
 * key by key against both lines.
 */
export const MIRRORED_DETAIL_SOURCE_ICONS: Readonly<Record<string, string>> = {
  spotify: '🎵',
  spotify_public: '🎵',
  tidal: '🌊',
  youtube: '▶',
  beatport: '🎛',
  deezer: '🎧',
  qobuz: '♫',
  soulsync: '♥',
  newpipe: '▶',
  setlistfm: '🎤',
  road_trip: '🚗',
  soundcloud: '☁',
};

/** Same keys; an unlisted source falls back to its RAW name (1089). */
export const MIRRORED_DETAIL_SOURCE_LABELS: Readonly<Record<string, string>> = {
  spotify: 'Spotify',
  spotify_public: 'Spotify',
  tidal: 'Tidal',
  youtube: 'YouTube',
  beatport: 'Beatport',
  deezer: 'Deezer',
  qobuz: 'Qobuz',
  soulsync: 'SoulSync',
  newpipe: 'NewPipe',
  setlistfm: 'setlist.fm',
  road_trip: 'Road trip',
  soundcloud: 'SoundCloud',
};

export function mirroredDetailSourceIcon(source: string): string {
  return MIRRORED_DETAIL_SOURCE_ICONS[source] ?? '📋';
}

export function mirroredDetailSourceLabel(source: string): string {
  return MIRRORED_DETAIL_SOURCE_LABELS[source] ?? source;
}

export interface MirroredTrack {
  /** its row. the same one through a batch edit, a new one after any other */
  id?: number;
  position?: number;
  /** which song it is, for a batch edit; none on a song hidden from you */
  source_track_id?: string | null;
  track_name?: string;
  artist_name?: string;
  album_name?: string;
  duration_ms?: number;
  image_url?: string;
  /** when it joined the playlist, for sort by date added */
  added_at?: string | null;
  /** where it stands: core/playlists/track_status.py (#1721) */
  status?: MirroredTrackStatus;
  /** in the library, and on the server playlist or why not (#2235) */
  server_placement?: ServerPlacement | null;
  /** for a duplicate: the playlist track it shares a file with */
  server_placement_with?: string;
  /** the profile that added it, on a user playlist */
  added_by_profile_id?: number | null;
  /** hidden from this profile: an explicit song on a playlist shared with it */
  hidden?: 'explicit';
  /** a curated mirror's row (#2506): you put it in, or kept after the source dropped it */
  origin?: 'manual' | 'kept' | null;
}

/** core/sync/server_placement.py */
export type ServerPlacement = 'on_playlist' | 'duplicate' | 'not_on_server';

export type MirroredTrackStatus =
  | 'in_library'
  /** downloaded, and kept out of the library (#3121) */
  | 'apart'
  | 'wishlisted'
  | 'needs_match'
  | 'missing'
  | 'unchecked';

/** Hero artwork: playlist cover → the first track that has art → none (1092). */
export function mirroredHeroArt(
  imageUrl: string | null | undefined,
  tracks: readonly MirroredTrack[],
): string {
  return imageUrl || tracks.find((t) => t.image_url)?.image_url || '';
}

/**
 * The meta line's runtime (1095-1097). Rounded to whole MINUTES first, so the
 * hour/minute split derives from the rounded value, not the raw ms. `totalMs`
 * comes back because the vanilla gates the whole segment on it being truthy
 * (1133), not on the label.
 */
export function mirroredTotalRuntime(tracks: readonly MirroredTrack[]): {
  totalMs: number;
  label: string;
} {
  const totalMs = tracks.reduce((sum, t) => sum + (t.duration_ms || 0), 0);
  const totalMin = Math.round(totalMs / 60000);
  const label =
    totalMin >= 60
      ? i18nT('sync.mirrored.runtimeHoursMinutes', {
          defaultValue: '{{hours}} hr {{minutes}} min',
          hours: Math.floor(totalMin / 60),
          minutes: totalMin % 60,
        })
      : i18nT('sync.mirrored.runtimeMinutes', {
          defaultValue: '{{minutes}} min',
          minutes: totalMin,
        });
  return { totalMs, label };
}

/**
 * The track row's duration (1100) — an INLINE duplicate, not formatDuration: a
 * missing or zero duration renders EMPTY here where formatDuration renders
 * '0:00'. Transcribed rather than reused so the cell stays blank.
 */
export function mirroredRowDuration(durationMs: number | null | undefined): string {
  if (!durationMs) return '';
  const minutes = Math.floor(durationMs / 60000);
  const seconds = String(Math.floor((durationMs % 60000) / 1000)).padStart(2, '0');
  return `${minutes}:${seconds}`;
}

/**
 * The track shape the discovery modal expects, built from the mirror's own
 * rows (discoverMirroredPlaylist, 2073-2079).
 *
 * The id ladder matters: a mirror row that never carried a provider id falls
 * back to `mirrored_<row id>`, which is what the backend then matches on.
 * `artists` is a single-element array of the flat artist_name, not a list.
 */
export function mirroredDiscoveryTracks(
  tracks: readonly { id?: number; source_track_id?: string | null; [key: string]: unknown }[],
): {
  id: string;
  name: unknown;
  artists: unknown[];
  album: unknown;
  duration_ms: number;
}[] {
  return tracks.map((t) => ({
    id: t.source_track_id || `mirrored_${t.id}`,
    name: t.track_name,
    artists: [t.artist_name],
    album: t.album_name || '',
    duration_ms: (t.duration_ms as number) || 0,
  }));
}

/**
 * retryFailedMirroredDiscovery (2155-2194) — the discovery modal's
 * "Retry Failed (N)" button.
 *
 * It lives here, and SourceModals calls it directly, so no mount site can
 * forget to supply it: the button is gated on the callback existing, which is
 * exactly how it silently never rendered before.
 *
 * Answers how many tracks it started retrying: 0 when nothing needed it, null
 * when it couldn't start. A download waiting on the retry (#1912) reads that.
 */
export async function retryFailedMirroredDiscovery(
  hash: string,
  vertical: Pick<SourceVertical, 'patchState' | 'resumeDiscovery'>,
): Promise<number | null> {
  const playlistId = hash.replace('mirrored_', '');
  try {
    const data = await postRetryFailedDiscovery(playlistId);
    if (data.error) {
      window.showToast?.(
        i18nT('sync.mirrored.errorPrefix', {
          defaultValue: 'Error: {{error}}',
          error: data.error,
        }),
        'error',
      );
      return null;
    }
    if (data.retry_count === 0) {
      window.showToast?.(
        i18nT('sync.mirrored.allTracksFound', { defaultValue: 'All tracks already found!' }),
        'success',
      );
      return 0;
    }
    const retryCount = data.retry_count ?? 0;
    vertical.patchState(hash, (s) => ({
      ...s,
      phase: 'discovering',
      discoveryProgress: 0,
      // #815: the baseline the completion toast reports against (2178-2181).
      retryDiscovery: { matchesBefore: s.spotifyMatches || 0, retryCount },
    }));
    vertical.resumeDiscovery(hash);
    window.showToast?.(
      i18nT('sync.mirrored.retryingFailed', {
        count: retryCount,
        defaultValue: 'Retrying {{count}} failed tracks...',
      }),
      'info',
    );
    return retryCount;
  } catch (err) {
    window.showToast?.(
      i18nT('sync.mirrored.errorRetryingDiscovery', {
        defaultValue: 'Error retrying discovery: {{error}}',
        error:
          err instanceof Error
            ? err.message
            : i18nT('sync.mirrored.unknownError', { defaultValue: 'unknown error' }),
      }),
      'error',
    );
    return null;
  }
}

/**
 * The pipeline phase a row carries when there is no live state (530-533).
 * Null when the row has no pipeline_state or an unrecognised status.
 */
export function pipelinePhaseFor(row: MirroredPlaylistRow): string | null {
  const s = row.pipeline_state;
  if (!s) return null;
  if (s.status === 'running') return 'pipeline_running';
  if (s.status === 'finished') return 'pipeline_complete';
  if (s.status === 'error' || s.status === 'skipped') return 'pipeline_error';
  return null;
}

export interface MirroredPhaseLine {
  text: string;
  color: string;
}

/**
 * The phase line. The vanilla has THREE writers for this span and they
 * disagree: renderMirroredCard (548-569) shows a discovery percent and falls
 * back to the row's track_count; updateMirroredCardPhase (839-875) shows a
 * bare "Discovering..." and no track_count fallback; and
 * hydrateMirroredDiscoveryStates (1021-1031) has no pipeline arms at all. So
 * a live card reads "Discovering 40%", drops to "Discovering...", then
 * returns to "40%" after a refresh.
 *
 * DECLARED UNIFICATION: renderMirroredCard wins — it is the only writer that
 * runs for every card and the only one with the pipeline arms. Colours agree
 * across all three, so those are uncontested.
 */
export function mirroredPhaseLine(
  phase: string | null | undefined,
  state: {
    pipeline_progress?: number;
    pipeline_phase?: string;
    discoveryProgress?: number;
    spotifyMatches?: number;
    spotifyTotal?: number;
  } | null,
  row: MirroredPlaylistRow,
): MirroredPhaseLine | null {
  if (!phase) return null;
  switch (phase) {
    case 'pipeline_running':
      return {
        text: i18nT('sync.mirrored.phaseProgress', {
          defaultValue: '{{phase}} {{progress}}%',
          phase:
            state?.pipeline_phase ||
            i18nT('sync.mirrored.pipelineRunning', { defaultValue: 'Pipeline running' }),
          progress: state?.pipeline_progress ?? 0,
        }),
        color: '#38bdf8',
      };
    case 'pipeline_complete':
      return {
        text: i18nT('sync.mirrored.pipelineComplete', { defaultValue: 'Pipeline complete' }),
        color: '#22c55e',
      };
    case 'pipeline_error':
      return {
        text: i18nT('sync.mirrored.pipelineError', { defaultValue: 'Pipeline error' }),
        color: '#ef4444',
      };
    case 'discovering':
      return {
        text: i18nT('sync.mirrored.discoveringPercent', {
          defaultValue: 'Discovering {{percent}}%',
          percent: state?.discoveryProgress ?? 0,
        }),
        color: '#a78bfa',
      };
    case 'discovered':
      // The track_count fallback is renderMirroredCard's (561), not the
      // live writer's — see the unification note above.
      // The live state only knows a count while this session watched the
      // discovery run. A playlist identified earlier (or one whose tracks came
      // with ids, like a Deezer mirror) has its count on the row: without it a
      // fully identified playlist of 1,583 read "Discovered 0/1583".
      return {
        text: i18nT('sync.mirrored.discoveredRatio', {
          defaultValue: 'Discovered {{matched}}/{{total}}',
          matched: state?.spotifyMatches || row.discovered_count || 0,
          total: state?.spotifyTotal || row.track_count || 0,
        }),
        color: '#22c55e',
      };
    case 'syncing':
      return {
        text: i18nT('sync.mirrored.syncing', { defaultValue: 'Syncing...' }),
        color: '#3b82f6',
      };
    case 'sync_complete':
      return { text: i18nT('sync.mirrored.synced', { defaultValue: 'Synced' }), color: '#3b82f6' };
    case 'downloading':
      return {
        text: i18nT('sync.mirrored.downloading', { defaultValue: 'Downloading...' }),
        color: '#f59e0b',
      };
    case 'download_complete':
      return {
        text: i18nT('sync.mirrored.downloaded', { defaultValue: 'Downloaded' }),
        color: '#22c55e',
      };
    default:
      return null;
  }
}

export interface MirroredRatio {
  text: string;
  complete: boolean;
}

/**
 * The discovery ratio (575-582). Only rendered once something is discovered.
 * `sourceName` is the vanilla's currentMusicSourceName — a global that is
 * declared and never reassigned (live bug #5), so it always reads 'Spotify';
 * the caller passes whatever the React shell really knows.
 */
export function mirroredRatio(row: MirroredPlaylistRow, sourceName: string): MirroredRatio | null {
  const disc = row.discovered_count || 0;
  if (disc <= 0) return null;
  const tot = row.total_count || row.track_count || 0;
  return {
    text: i18nT('sync.mirrored.ratio', {
      defaultValue: '{{found}}/{{total}} discovered on {{source}}',
      found: disc,
      total: tot,
      source: sourceName,
    }),
    complete: disc >= tot,
  };
}

/**
 * "Mirrored <ago>" (timeAgo, 1045-1061). A bare ISO string is assumed UTC —
 * the guard checks for 'Z', a '+' offset, or a '-' at index >= 10 (so the
 * date's own hyphens don't count).
 */
export function timeAgo(dateStr: string | null | undefined, now: number): string {
  if (!dateStr) return '';
  let ts = dateStr;
  if (!ts.includes('Z') && !ts.includes('+') && !ts.includes('-', 10)) ts += 'Z';
  const diff = now - new Date(ts).getTime();
  const secs = Math.floor(diff / 1000);
  if (secs < 5) return i18nT('sync.mirrored.timeJustNow', { defaultValue: 'just now' });
  if (secs < 60) {
    return i18nT('sync.mirrored.timeSecondsAgo', {
      count: secs,
      defaultValue: '{{count}}s ago',
    });
  }
  const mins = Math.floor(secs / 60);
  if (mins < 60) {
    return i18nT('sync.mirrored.timeMinutesAgo', {
      count: mins,
      defaultValue: '{{count}}m ago',
    });
  }
  const hrs = Math.floor(mins / 60);
  if (hrs < 24) {
    return i18nT('sync.mirrored.timeHoursAgo', { count: hrs, defaultValue: '{{count}}h ago' });
  }
  const days = Math.floor(hrs / 24);
  if (days < 30) {
    return i18nT('sync.mirrored.timeDaysAgo', { count: days, defaultValue: '{{count}}d ago' });
  }
  return i18nT('sync.mirrored.timeMonthsAgo', {
    count: Math.floor(days / 30),
    defaultValue: '{{count}}mo ago',
  });
}

/** The registry key / fake hash — the 'mirrored_' marker is PART of the id. */
export function mirroredHash(id: number | string): string {
  return `mirrored_${id}`;
}

/**
 * is there a discovery worth reopening? needs a non-fresh phase AND the
 * playlist behind it. a pipeline run after "clear identification" paints a phase
 * onto an empty state, and opening that showed a 0 track discovery modal with
 * nothing to do (#1405).
 */
export function mirroredDiscoveryReopenable(
  state: { phase?: string; playlist?: unknown } | undefined,
): boolean {
  if (!state || !state.phase || state.phase === 'fresh') return false;
  const count = Number((state.playlist as { track_count?: number } | undefined)?.track_count ?? 0);
  return count > 0;
}

/**
 * The pipeline's state writer — applyMirroredPipelineState (auto-sync.js
 * 2443-2464). `patchState` both materialises an absent entry and merges, which
 * is what the vanilla's `{ ...(youtubePlaylistStates[hash] || {}), ... }`
 * assignment does.
 *
 * It lives HERE, not in the mirrored tab, because the page owns the one
 * pipeline controller now (the tab building its own gave the app two poller
 * maps on the same endpoint). The page needs this writer to construct that
 * controller, and re-deriving `mirroredHash` + `applyPipelineState` up there
 * would put one decision in two places — with the copy at the mount site being
 * the one that drifts.
 */
export function mirroredPipelineStateWriter(
  vertical: Pick<SourceVertical, 'patchState'>,
): (playlistId: number, state: MirroredPipelineState) => void {
  return (playlistId, state) => {
    vertical.patchState(mirroredHash(playlistId), (s) => ({
      ...s,
      ...applyPipelineState(s.phase, state),
    }));
  };
}

/* ── where each track stands (#1721) ─────────────────────────────────────── */

/**
 * the chip a track row carries. in library is the resting state and says
 * nothing, same as a healthy card, and "not checked yet" would sit on every row
 * of a fresh playlist, so the strip says that once instead.
 */
export function trackStatusChip(status: MirroredTrackStatus | undefined): string | null {
  switch (status) {
    case 'apart':
      return i18nT('sync.mirrored.statusApart', { defaultValue: 'Kept out of the library' });
    case 'wishlisted':
      return i18nT('sync.mirrored.statusWishlisted', { defaultValue: 'Wishlisted' });
    case 'needs_match':
      return i18nT('sync.mirrored.statusNeedsMatch', { defaultValue: 'Needs a match' });
    case 'missing':
      return i18nT('sync.mirrored.statusNotDownloaded', { defaultValue: 'Not downloaded' });
    default:
      return null;
  }
}

export interface TrackStatusSegment {
  status: MirroredTrackStatus;
  count: number;
  label: string;
}

const STRIP_ORDER: MirroredTrackStatus[] = [
  'in_library',
  'apart',
  'wishlisted',
  'needs_match',
  'missing',
  'unchecked',
];

/** "103 in library · 9 wishlisted · 42 need a match", empty statuses left out. */
export function trackStatusSegments(
  counts: Partial<Record<MirroredTrackStatus, number>> | null | undefined,
): TrackStatusSegment[] {
  if (!counts) return [];
  const label = (status: MirroredTrackStatus, n: number): string => {
    switch (status) {
      case 'in_library':
        return i18nT('sync.mirrored.segInLibrary', { defaultValue: 'in library' });
      case 'apart':
        return i18nT('sync.mirrored.segApart', { defaultValue: 'kept out of the library' });
      case 'wishlisted':
        return i18nT('sync.mirrored.segWishlisted', { defaultValue: 'wishlisted' });
      case 'needs_match':
        return i18nT('sync.mirrored.segNeedsMatch', {
          count: n,
          defaultValue_one: 'needs a match',
          defaultValue_other: 'need a match',
        });
      case 'missing':
        return i18nT('sync.mirrored.segNotDownloaded', { defaultValue: 'not downloaded' });
      default:
        // nothing has checked these against the library yet. the detail
        // modal checks them on open (#1910), so this is a passing state
        return i18nT('sync.mirrored.segNotChecked', { defaultValue: 'not checked yet' });
    }
  };
  return STRIP_ORDER.flatMap((status) => {
    const count = counts[status] ?? 0;
    return count > 0 ? [{ status, count, label: label(status, count) }] : [];
  });
}

/** the card's link text, or null when there's nothing to review. it counts
 *  every unconfirmed wing it guess, the pool it opens, including ones already
 *  downloaded. it said "need a match", the playlist page's word for a song
 *  nothing will download, so one playlist read 1239 here and 6 there (Storm) */
export function needsMatchLabel(row: { needs_match_count?: number }): string | null {
  const n = row.needs_match_count ?? 0;
  return n > 0
    ? i18nT('sync.mirrored.guessesToReview', {
        count: n,
        defaultValue_one: '{{count}} guess to review',
        defaultValue_other: '{{count}} guesses to review',
      })
    : null;
}

/* ── in the library vs on the server playlist (#2235) ────────────────────── */

const SERVER_NAMES: Record<string, string> = {
  plex: 'Plex',
  jellyfin: 'Jellyfin',
  emby: 'Emby',
  navidrome: 'Navidrome',
};

/** "Jellyfin", or "your server" when the payload doesn't say which */
export function serverName(serverType: string | null | undefined): string {
  return (
    SERVER_NAMES[String(serverType ?? '').toLowerCase()] ??
    i18nT('sync.mirrored.yourServer', { defaultValue: 'your server' })
  );
}

export interface PlacementSegment {
  placement: Exclude<ServerPlacement, 'on_playlist'>;
  count: number;
  label: string;
  title: string;
}

/**
 * the tracks soulsync has that the server playlist doesn't hold. "167 in
 * library" sat over a 149-track jellyfin playlist and nothing said why, so
 * the strip says it: the ones the server doesn't know yet, and the ones that
 * share a file with another track of the playlist. empty when they all made it
 * or no sync has read the playlist back.
 */
export function placementSegments(
  counts: Partial<Record<ServerPlacement, number>> | null | undefined,
  serverType: string | null | undefined,
): PlacementSegment[] {
  if (!counts) return [];
  const server = serverName(serverType);
  const out: PlacementSegment[] = [];
  const missing = counts.not_on_server ?? 0;
  if (missing > 0) {
    out.push({
      placement: 'not_on_server',
      count: missing,
      label: i18nT('sync.mirrored.notOnServerPlaylist', {
        defaultValue: 'not on the {{server}} playlist',
        server,
      }),
      title: i18nT('sync.mirrored.notOnServerTitle', {
        count: missing,
        defaultValue_one:
          "In your library, but {{server}} doesn't have this file under the id SoulSync knows yet. Scan the library on {{server}}, then in SoulSync, and sync again.",
        defaultValue_other:
          "In your library, but {{server}} doesn't have these files under the id SoulSync knows yet. Scan the library on {{server}}, then in SoulSync, and sync again.",
        server,
      }),
    });
  }
  const dupes = counts.duplicate ?? 0;
  if (dupes > 0) {
    out.push({
      placement: 'duplicate',
      count: dupes,
      label: i18nT('sync.mirrored.sharesFile', {
        count: dupes,
        defaultValue_one: 'shares a file with another track',
        defaultValue_other: 'share a file with another track',
      }),
      title: i18nT('sync.mirrored.duplicateTitle', {
        count: dupes,
        defaultValue_one:
          '{{server}} holds a file on a playlist once. This track matched the same file as an earlier track, so it is on the playlist once.',
        defaultValue_other:
          '{{server}} holds a file on a playlist once. These tracks matched the same file as an earlier track, so it is on the playlist once.',
        server,
      }),
    });
  }
  return out;
}

/** the row chip for an in-library track the server playlist doesn't hold */
export function placementChip(
  track: Pick<MirroredTrack, 'status' | 'server_placement' | 'server_placement_with'>,
  serverType: string | null | undefined,
): { label: string; title: string } | null {
  if (track.status !== 'in_library') return null;
  const server = serverName(serverType);
  if (track.server_placement === 'not_on_server') {
    return {
      label: i18nT('sync.mirrored.chipNotOnServer', {
        defaultValue: 'Not on {{server}} yet',
        server,
      }),
      title: i18nT('sync.mirrored.chipNotOnServerTitle', {
        defaultValue:
          "In your library, but the {{server}} playlist doesn't hold it. Scan the library on {{server}}, then sync again.",
        server,
      }),
    };
  }
  if (track.server_placement === 'duplicate') {
    return {
      label: i18nT('sync.mirrored.chipSameFile', { defaultValue: 'Same file as another track' }),
      title: track.server_placement_with
        ? i18nT('sync.mirrored.chipSameFileAs', {
            defaultValue: 'On the playlist once, as {{other}}',
            other: track.server_placement_with,
          })
        : i18nT('sync.mirrored.chipSameFileEarlier', {
            defaultValue: 'On the playlist once, under an earlier track',
          }),
    };
  }
  return null;
}
