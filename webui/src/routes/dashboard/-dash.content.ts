/**
 * The dashboard content band — data layer.
 *
 * Two rails, both video-dashboard parity (Recently Added / Upcoming over
 * there):
 *
 * - Recently Added: /api/library/recently-added — the backend folds the
 *   per-track library_history rows into one card per album and backfills
 *   missing covers from the library's own art (most history rows carry none).
 *   Each card also carries the newest landed track's title + file_path so a
 *   click can hand it straight to the media player.
 *
 * - Fresh from your artists: /api/watchlist/recent-releases (flat rows off
 *   the `recent_releases` table the watchlist scan fills). A user with no
 *   watchlist falls back to the discover page's cached recent-releases feed —
 *   same card shape, broader source. A click checks ownership and either
 *   plays (owned) or opens the standard download-missing modal (not owned),
 *   the same sequence the discover page's release cards run.
 */

import { t as i18nT } from '@/i18n';
import { getShellBridge } from '@/platform/shell/bridge';

export interface RecentlyAddedAlbum {
  artistName: string;
  albumName: string;
  cover: string;
  /** The artist's own art — the card's fallback when `cover` 404s. */
  artistCover: string;
  /** SQLite CURRENT_TIMESTAMP of the newest track that landed. */
  addedAt: string;
  trackCount: number;
  /** "FLAC" / "MP3 320" — the newest row's quality, already uppercased. */
  quality: string;
  /** soulseek / tidal / qobuz / youtube — where the newest track came from. */
  source: string;
  /** The newest landed track, ready for playLibraryTrack. */
  playTitle: string;
  playFilePath: string;
  /** the library album it landed in, so the card can act on all of it.
   *  null when the library has no such album. */
  albumId: string | number | null;
  artistId: string | number | null;
}

interface RecentlyAddedRow {
  artist_name?: string;
  album_name?: string;
  thumb_url?: string;
  artist_thumb_url?: string;
  added_at?: string;
  track_count?: number;
  quality?: string;
  download_source?: string;
  play_title?: string;
  play_file_path?: string;
  album_id?: string | number | null;
  artist_id?: string | number | null;
}

/**
 * Open an artist from a rail card's name line.
 *
 * The ladder mirrors api-monitor's _navigateToArtistFromWishlist: a known
 * LIBRARY id wins (the rich page, no provider needed); otherwise resolve the
 * name against the library and jump on an exact match; otherwise a provider
 * id (fresh releases carry them) opens the source-only artist page; the
 * pre-filled Search is strictly the last resort.
 */
export async function openArtistFromRail(input: {
  name: string;
  libraryArtistId?: number | string | null;
  spotifyArtistId?: string | null;
}): Promise<void> {
  const name = (input.name ?? '').trim();
  if (input.libraryArtistId != null && input.libraryArtistId !== '') {
    void window.navigateToPage?.('artist-detail', {
      artistId: input.libraryArtistId,
      artistName: name,
    });
    return;
  }
  if (name) {
    try {
      const response = await fetch(
        `/api/library/artists?search=${encodeURIComponent(name)}&limit=5`,
      );
      const data = (await response.json()) as {
        artists?: Array<{ id?: number | string; name?: string }>;
      };
      const lower = name.toLowerCase();
      const exact = (data.artists ?? []).find((a) => (a.name ?? '').toLowerCase() === lower);
      if (exact && exact.id != null) {
        void window.navigateToPage?.('artist-detail', {
          artistId: exact.id,
          artistName: exact.name,
        });
        return;
      }
    } catch {
      // library unreachable — the ladder keeps descending
    }
  }
  if (input.spotifyArtistId) {
    void window.navigateToPage?.('artist-detail', {
      artistId: input.spotifyArtistId,
      artistSource: 'spotify',
      artistName: name,
      forceReload: true,
    });
    return;
  }
  // Last resort: the pre-filled Search (the wishlist resolver's fallback).
  void window.navigateToPage?.('search');
  setTimeout(() => {
    const searchInput = document.getElementById('enhanced-search-input') as HTMLInputElement | null;
    if (searchInput && name) {
      searchInput.value = name;
      searchInput.dispatchEvent(new Event('input', { bubbles: true }));
    }
  }, 350);
}

export async function fetchRecentlyAdded(limit = 20): Promise<RecentlyAddedAlbum[]> {
  try {
    const response = await fetch(`/api/library/recently-added?limit=${limit}`);
    if (!response.ok) return [];
    const payload = (await response.json()) as { albums?: RecentlyAddedRow[] };
    return (payload.albums ?? []).map((row) => ({
      artistName: row.artist_name ?? '',
      albumName: row.album_name ?? '',
      cover: row.thumb_url ?? '',
      artistCover: row.artist_thumb_url ?? '',
      addedAt: row.added_at ?? '',
      trackCount: row.track_count ?? 1,
      quality: row.quality ?? '',
      source: row.download_source ?? '',
      playTitle: row.play_title ?? '',
      playFilePath: row.play_file_path ?? '',
      albumId: row.album_id ?? null,
      artistId: row.artist_id ?? null,
    }));
  } catch {
    return [];
  }
}

/** "2m ago" / "3h ago" / "5d ago" — the video dashboard's tile caption style. */
export function relativeAge(iso: string, now: number): string {
  const t = Date.parse(iso.includes('T') || iso.includes('Z') ? iso : `${iso.replace(' ', 'T')}Z`);
  if (Number.isNaN(t)) return '';
  const seconds = Math.max(0, Math.floor((now - t) / 1000));
  if (seconds < 60) return i18nT('dashboard.time.justNow', { defaultValue: 'just now' });
  const minutes = Math.floor(seconds / 60);
  if (minutes < 60) {
    return i18nT('dashboard.time.minutesAgo', { defaultValue: '{{count}}m ago', count: minutes });
  }
  const hours = Math.floor(minutes / 60);
  if (hours < 24) {
    return i18nT('dashboard.time.hoursAgo', { defaultValue: '{{count}}h ago', count: hours });
  }
  const days = Math.floor(hours / 24);
  if (days < 31) {
    return i18nT('dashboard.time.daysAgo', { defaultValue: '{{count}}d ago', count: days });
  }
  const months = Math.floor(days / 30);
  return i18nT('dashboard.time.monthsAgo', { defaultValue: '{{count}}mo ago', count: months });
}

/** The card's file line: "FLAC · soulseek", degrading to whichever half exists. */
// podcasts report a mime type as their quality ("AUDIO/MPEG"), which is noise
// on a card. show the format name a person would say.
const MIME_FORMATS: Record<string, string> = {
  'AUDIO/MPEG': 'MP3',
  'AUDIO/MP3': 'MP3',
  'AUDIO/MP4': 'M4A',
  'AUDIO/X-M4A': 'M4A',
  'AUDIO/AAC': 'AAC',
  'AUDIO/OGG': 'OGG',
  'AUDIO/OPUS': 'OPUS',
  'AUDIO/FLAC': 'FLAC',
  'AUDIO/WAV': 'WAV',
};

export function readableQuality(quality: string): string {
  const q = quality.trim().toUpperCase();
  if (!q.includes('/')) return quality;
  return MIME_FORMATS[q] ?? q.slice(q.indexOf('/') + 1).replace(/^X-/, '');
}

export function fileBadge(quality: string, source: string): string {
  return [readableQuality(quality), source].filter(Boolean).join(' · ');
}

// ── Fresh from your artists ──────────────────────────────────────────────────

export interface FreshRelease {
  albumName: string;
  artistName: string;
  cover: string;
  /** YYYY-MM-DD from the provider; may be partial ("2026"). */
  releaseDate: string;
  trackCount: number;
  spotifyArtistId: string;
  itunesArtistId: string;
  deezerArtistId: string;
  /** Album ids + provider, for the album fetch behind the click. */
  albumSpotifyId: string;
  albumItunesId: string;
  albumDeezerId: string;
  sourceProvider: string;
  /** The library already holds this (artist, album) — the card badges it. */
  owned: boolean;
  /** True when this card came from the discover fallback, not the watchlist. */
  fromDiscover: boolean;
}

interface WatchlistReleaseRow {
  album_name?: string;
  release_date?: string;
  album_cover_url?: string;
  track_count?: number;
  source?: string;
  album_spotify_id?: string;
  album_itunes_id?: string;
  album_deezer_id?: string;
  artist_name?: string;
  spotify_artist_id?: string;
  itunes_artist_id?: string;
  deezer_artist_id?: string;
  owned?: boolean;
}

interface DiscoverAlbumRow {
  album_name?: string;
  artist_name?: string;
  album_cover_url?: string;
  release_date?: string;
  source?: string;
  album_spotify_id?: string;
  album_itunes_id?: string;
  album_deezer_id?: string;
  artist_spotify_id?: string;
}

function fromRow(row: WatchlistReleaseRow & DiscoverAlbumRow, fromDiscover: boolean): FreshRelease {
  return {
    albumName: row.album_name ?? '',
    artistName: row.artist_name ?? '',
    cover: row.album_cover_url ?? '',
    releaseDate: row.release_date ?? '',
    trackCount: row.track_count ?? 0,
    spotifyArtistId: row.spotify_artist_id ?? row.artist_spotify_id ?? '',
    itunesArtistId: row.itunes_artist_id ?? '',
    deezerArtistId: row.deezer_artist_id ?? '',
    albumSpotifyId: row.album_spotify_id ?? '',
    albumItunesId: row.album_itunes_id ?? '',
    albumDeezerId: row.album_deezer_id ?? '',
    sourceProvider:
      row.source ?? (row.album_spotify_id ? 'spotify' : row.album_deezer_id ? 'deezer' : 'itunes'),
    owned: Boolean((row as WatchlistReleaseRow).owned),
    fromDiscover,
  };
}

/**
 * Watchlist first — those are releases from artists the user explicitly
 * follows, which is the whole point of the rail. Only a completely empty
 * watchlist result falls back to the discover feed; a short watchlist list is
 * NOT topped up from discover, because mixing "your artists" with "artists
 * like yours" under one heading would make the heading a lie.
 */
export async function fetchFreshReleases(limit = 20): Promise<FreshRelease[]> {
  try {
    const response = await fetch(`/api/watchlist/recent-releases?limit=${limit}`);
    if (response.ok) {
      const payload = (await response.json()) as { releases?: WatchlistReleaseRow[] };
      const rows = payload.releases ?? [];
      if (rows.length > 0) return rows.map((r) => fromRow(r, false));
    }
  } catch {
    // fall through to discover
  }
  try {
    const response = await fetch('/api/discover/recent-releases');
    if (!response.ok) return [];
    const payload = (await response.json()) as { albums?: DiscoverAlbumRow[] };
    return (payload.albums ?? []).slice(0, limit).map((r) => fromRow(r, true));
  } catch {
    return [];
  }
}

// ── Fresh-release click: play when owned, download modal when not ────────────

interface AlbumDetailTrack {
  id?: string;
  name?: string;
  duration_ms?: number;
  track_number?: number;
}

interface AlbumDetail {
  id?: string;
  name?: string;
  image_url?: string;
  album_type?: string;
  total_tracks?: number;
  release_date?: string;
  images?: { url?: string }[];
  artists?: { id?: string; name?: string }[];
  tracks?: AlbumDetailTrack[];
}

interface OwnedEntry {
  owned?: boolean;
  track_id?: number | string;
  title?: string;
  file_path?: string;
  bitrate?: number | string;
}

/**
 * Every track owned → owned. "Most" is not enough: playing an album the user
 * is missing half of, instead of offering to complete it, buries the gap.
 */
export function albumIsOwned(
  ownedTracks: Record<string, OwnedEntry>,
  trackNames: string[],
): OwnedEntry | null {
  if (trackNames.length === 0) return null;
  let first: OwnedEntry | null = null;
  for (const name of trackNames) {
    const entry = ownedTracks[name];
    if (!entry?.owned || !entry.file_path) return null;
    first ??= entry;
  }
  return first;
}

/**
 * The standard release-card click, same sequence as the discover page's
 * recent-releases cards (-discover.use-album-open.ts openRecentAlbum — kept as
 * a local twin rather than a cross-route import; the dashboard deliberately
 * imports nothing from page modules): fetch the album's tracks, then either
 * hand the first track to the media player (fully owned) or open the shared
 * download-missing modal with the full track list (anything missing).
 */
export async function openFreshRelease(release: FreshRelease): Promise<void> {
  window.showLoadingOverlay?.(
    i18nT('dashboard.content.loadingTracks', {
      defaultValue: 'Loading tracks for {{album}}...',
      album: release.albumName,
    }),
  );
  try {
    const source = release.sourceProvider || (release.albumSpotifyId ? 'spotify' : 'itunes');
    const albumId =
      source === 'spotify'
        ? release.albumSpotifyId
        : source === 'deezer'
          ? release.albumDeezerId
          : release.albumItunesId;
    if (!albumId) {
      throw new Error(
        i18nT('dashboard.content.noAlbumId', {
          defaultValue: 'No {{source}} album ID available',
          source,
        }),
      );
    }
    const params = new URLSearchParams({ name: release.albumName, artist: release.artistName });
    const response = await fetch(`/api/discover/album/${source}/${albumId}?${params}`);
    if (!response.ok) {
      throw new Error(
        i18nT('dashboard.content.fetchFailed', { defaultValue: 'Failed to fetch album tracks' }),
      );
    }
    const albumData = (await response.json()) as AlbumDetail;
    if (!albumData.tracks?.length) {
      throw new Error(
        i18nT('dashboard.content.emptyAlbum', { defaultValue: 'No tracks found in album' }),
      );
    }

    const trackNames = albumData.tracks.map((t) => t.name ?? '').filter(Boolean);
    let ownedFirst: OwnedEntry | null = null;
    try {
      const check = await fetch('/api/library/check-tracks', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          artist_name: release.artistName,
          album_name: release.albumName,
          tracks: trackNames.map((name) => ({ name })),
        }),
      });
      if (check.ok) {
        const payload = (await check.json()) as { owned_tracks?: Record<string, OwnedEntry> };
        ownedFirst = albumIsOwned(payload.owned_tracks ?? {}, trackNames);
      }
    } catch {
      ownedFirst = null; // an unreachable check falls through to the modal
    }

    if (ownedFirst) {
      window.hideLoadingOverlay?.();
      getShellBridge()?.playLibraryTrack(
        {
          id: ownedFirst.track_id ?? -1,
          title: ownedFirst.title ?? trackNames[0],
          file_path: ownedFirst.file_path ?? '',
          bitrate: ownedFirst.bitrate ?? null,
        },
        release.albumName,
        release.artistName,
      );
      return;
    }

    // The modal reads the discover context contract (its other callers all
    // build it): an album with an IMAGES array, track artists as NAME STRINGS,
    // and an artist carrying source + per-provider ids. Thin {id, name} shapes
    // rendered the modal header context-less.
    const albumForModal = {
      id: albumData.id,
      name: albumData.name ?? release.albumName,
      album_type: albumData.album_type || 'album',
      total_tracks: albumData.total_tracks || albumData.tracks.length,
      release_date: albumData.release_date || release.releaseDate,
      images:
        albumData.images && albumData.images.length
          ? albumData.images
          : [{ url: albumData.image_url || release.cover }].filter((img) => img.url),
    };
    const albumArtist = albumData.artists?.[0];
    const trackArtists = (track: AlbumDetailTrack & { artists?: { name?: string }[] }) => {
      const list = track.artists ?? albumData.artists ?? [{ name: release.artistName }];
      return list.map((a) => a?.name || a);
    };
    const spotifyTracks = albumData.tracks.map((track) => ({
      id: track.id,
      name: track.name,
      artists: trackArtists(track),
      album: albumForModal,
      duration_ms: track.duration_ms || 0,
      track_number: track.track_number || 0,
    }));
    const artistContext = {
      id: release.spotifyArtistId || albumArtist?.id || '',
      name: release.artistName || albumArtist?.name || '',
      source,
      spotify_artist_id:
        release.spotifyArtistId || (source === 'spotify' ? (albumArtist?.id ?? '') : ''),
      itunes_artist_id:
        release.itunesArtistId || (source === 'itunes' ? (albumArtist?.id ?? '') : ''),
      deezer_artist_id:
        release.deezerArtistId || (source === 'deezer' ? (albumArtist?.id ?? '') : ''),
    };
    await window.openDownloadMissingModalForYouTube?.(
      // The modal keys EVERYTHING off this prefix: discover_album_ is what
      // unlocks the album hero (artist name + art + album context). An
      // unrecognised prefix — recent_album_ was — falls through to the
      // 'YouTube playlist' framing with no context at all, which is exactly
      // the broken header this replaced. Same prefix discover's own
      // recent-release cards use for the same entity.
      `discover_album_${albumId}`,
      albumData.name ?? release.albumName,
      spotifyTracks,
      artistContext,
      albumForModal,
    );
    window.hideLoadingOverlay?.();
  } catch (error) {
    window.hideLoadingOverlay?.();
    const message = error instanceof Error ? error.message : String(error);
    window.showToast?.(
      i18nT('dashboard.content.loadFailed', {
        defaultValue: 'Failed to load album: {{message}}',
        message,
      }),
      'error',
    );
  }
}
