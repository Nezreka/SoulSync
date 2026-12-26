import { t as i18nT } from '@/i18n';

import type { InspectorCandidate } from '../../features/downloads/inspector';
import type { EnhancedAlbum } from './-artist-detail.enhanced';

import { streamInspection } from '../../features/downloads/inspector';
import { getAlbumCanonicalSource } from './-artist-detail.enhanced-album';

/**
 * Redownload (library.js: showTrackRedownloadModal 3348, _streamRedownloadSources
 * 3575, _pollRedownloadProgress 3813, redownloadLibraryAlbum 3890). Requests,
 * the NDJSON source stream, the progress poller, and the pure label helpers;
 * the 3-step modal UI lives in -ui/redownload-modal.tsx.
 *
 * The vanilla kept the chosen metadata in an IMPLICIT GLOBAL `selectedMeta`
 * (3497 — never declared, leaked onto window). The port holds it in component
 * state; that bug does not come along.
 */

export const REDOWNLOAD_FORMATS = ['FLAC', 'MP3', 'OPUS', 'OGG', 'M4A', 'WAV'];

/** The header format badge: known audio extensions only (3355-3356). */
export function trackFormatBadge(filePath: unknown): string {
  const ext =
    String(filePath || '')
      .split('.')
      .pop()
      ?.toUpperCase() ?? '';
  return REDOWNLOAD_FORMATS.includes(ext) ? ext : '';
}

export const METADATA_SOURCE_ICONS: Record<string, string> = {
  spotify: '🟢',
  itunes: '🍎',
  deezer: '🟣',
  hydrabase: '🔷',
};

export const METADATA_SOURCE_LABELS: Record<string, string> = {
  spotify: 'Spotify',
  itunes: 'Apple Music',
  deezer: 'Deezer',
  discogs: 'Discogs',
  hydrabase: 'Hydrabase',
};

export interface RedownloadMetadataResult {
  name?: string;
  artist?: string;
  album?: string;
  image_url?: string;
  duration_ms?: number;
  match_score?: number;
  is_current_match?: boolean;
  _source?: string;
}

export interface RedownloadMetadataResponse {
  metadata_results: Record<string, RedownloadMetadataResult[]>;
  best_match?: { source?: string } | null;
  current_track?: {
    id?: number | string;
    thumb_url?: string;
    file_path?: string;
    bitrate?: number;
    duration_ms?: number;
  } | null;
}

export async function searchRedownloadMetadata(
  trackId: unknown,
): Promise<RedownloadMetadataResponse> {
  const response = await fetch(`/api/library/track/${trackId}/redownload/search-metadata`, {
    method: 'POST',
  });
  const data = await response.json();
  if (!data.success) throw new Error(data.error);
  return data;
}

/**
 * The redownload modal's source stream (see streamInspection). `upgrade`
 * holds every hit to the track's quality-profile cutoff as well.
 */
export function streamRedownloadSources(
  trackId: unknown,
  metadata: RedownloadMetadataResult,
  onSource: Parameters<typeof streamInspection>[2],
  options: { upgrade?: boolean } = {},
): Promise<InspectorCandidate[]> {
  return streamInspection(
    `/api/library/track/${trackId}/redownload/search-sources`,
    options.upgrade ? { metadata, upgrade: true } : { metadata },
    onSource,
  );
}

/** candidate null: the server looks for one itself and never takes a file the
 *  song already came from. returns the batch to follow. */
export async function startRedownloadRequest(
  trackId: unknown,
  metadata: RedownloadMetadataResult,
  candidate: InspectorCandidate | null,
  deleteOldFile: boolean,
): Promise<string> {
  // A rejected row the user chose anyway: say which rule they overrode, for
  // this one grab. The server only acts on quality overrides.
  const override =
    candidate?.decision && !candidate.decision.accepted
      ? { code: candidate.decision.code, stage: candidate.decision.stage }
      : undefined;
  const response = await fetch(`/api/library/track/${trackId}/redownload/start`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      metadata,
      ...(candidate ? { candidate } : { auto: true }),
      delete_old_file: deleteOldFile,
      override,
    }),
  });
  const data = await response.json();
  if (!data.success) throw new Error(data.error);
  return String(data.batch_id ?? '');
}

let progressTimer: ReturnType<typeof setInterval> | null = null;
let progressSafetyTimer: ReturnType<typeof setTimeout> | null = null;

/** what the one download of a redownload batch is doing */
interface RedownloadTask {
  status?: string;
  progress?: number;
  error_message?: string | null;
}

/**
 * Follow the redownload's own batch every 1.5s until its one download is over.
 * (It used to read every transfer on the server and call the batch leaving the
 * active list a success, so a failed download said "File replaced".) Five
 * minutes on it stops asking and says where to look.
 */
export function followRedownload(
  batchId: string,
  callbacks: {
    onTick: (progress: { pct: number; text: string }) => void;
    onComplete: () => void;
    onFailed: (why: string) => void;
    onTimeout: () => void;
  },
): void {
  stopRedownloadProgress();
  let over = false;
  const stop = () => {
    over = true;
    stopRedownloadProgress();
  };

  progressTimer = setInterval(() => {
    if (over) return;
    void (async () => {
      try {
        const response = await fetch(
          `/api/playlists/${encodeURIComponent(batchId)}/download_status`,
        );
        if (over) return;
        if (response.status === 404) {
          // finished and cleared away while nobody looked
          stop();
          callbacks.onTimeout();
          return;
        }
        if (!response.ok) return;
        const task = ((await response.json()) as { tasks?: RedownloadTask[] }).tasks?.[0];
        if (over || !task) return;
        const pct = Math.round(Number(task.progress) || 0);
        switch (task.status) {
          case 'completed':
            stop();
            callbacks.onTick({
              pct: 100,
              text: i18nT('artist.redownload.done', {
                defaultValue: 'Done. The new file took the old one’s place.',
              }),
            });
            window.showToast?.(
              i18nT('artist.redownload.replaced', {
                defaultValue: 'The new file took the old one’s place',
              }),
              'success',
            );
            callbacks.onComplete();
            break;
          case 'failed':
          case 'not_found':
          case 'cancelled':
          case 'skipped':
          case 'already_owned':
            stop();
            callbacks.onFailed(String(task.error_message || ''));
            break;
          case 'downloading':
            callbacks.onTick({
              pct: Math.min(95, pct),
              text: i18nT('artist.redownload.downloading', {
                defaultValue: 'Downloading... {{pct}}%',
                pct,
              }),
            });
            break;
          case 'post_processing':
            callbacks.onTick({
              pct: 95,
              text: i18nT('artist.redownload.checking', {
                defaultValue: 'Checking it and putting it in your library...',
              }),
            });
            break;
          default:
            callbacks.onTick({
              pct: 0,
              text: i18nT('artist.redownload.looking', { defaultValue: 'Looking for the file...' }),
            });
        }
      } catch {
        /* ignore poll errors */
      }
    })();
  }, 1500);

  progressSafetyTimer = setTimeout(() => {
    if (!over) {
      stop();
      callbacks.onTimeout();
    }
  }, 300_000);
}

export function stopRedownloadProgress(): void {
  if (progressTimer) clearInterval(progressTimer);
  if (progressSafetyTimer) clearTimeout(progressSafetyTimer);
  progressTimer = null;
  progressSafetyTimer = null;
}

/** the files the song came from so far, to tell them from another copy */
export async function filesHad(trackId: unknown): Promise<Set<string>> {
  try {
    const response = await fetch(`/api/library/v2/tracks/${trackId}/source-info`);
    const { downloads } = (await response.json()) as {
      downloads?: { source_username?: string; source_filename?: string }[];
    };
    return new Set((downloads ?? []).map((d) => `${d.source_username}|${d.source_filename}`));
  } catch {
    return new Set();
  }
}

/** close enough to the song to take without asking: its own match, or nearly
 *  the same name, artist and length */
export function sureMatch(data: RedownloadMetadataResponse): RedownloadMetadataResult | null {
  const source = data.best_match?.source;
  const best = source ? data.metadata_results[source]?.[0] : undefined;
  if (!source || !best) return null;
  return best.is_current_match || (best.match_score ?? 0) >= 0.9
    ? { ...best, _source: source }
    : null;
}

// ---- Album redownload (#911) ----

/**
 * redownloadLibraryAlbum (3890): the album's CANONICAL source — the same one
 * the Enhanced view tags + displays it as — wins. Redownload must pull THAT
 * exact edition, not a fresh search that can resolve to a different one
 * (issue: matched the 66-track 'Original Soundtrack Collection', a search got
 * the 19-track 'Volume 1'). Ends in the shared Download Missing modal, which
 * stays in shared-helpers.js.
 */
export async function redownloadAlbumFlow(album: EnhancedAlbum, artistName: string): Promise<void> {
  const albumName = String(album.title || '');
  const spotifyAlbumId = String(album.spotify_album_id || '');
  const itunesAlbumId = String(album.itunes_album_id || '');
  const canonical = getAlbumCanonicalSource(album);

  if (!canonical && !spotifyAlbumId && !itunesAlbumId && !albumName) {
    window.showToast?.(
      i18nT('artist.redownload.noAlbum', {
        defaultValue: 'No album ID or name available for redownload',
      }),
      'warning',
    );
    return;
  }

  // The Spotify/iTunes endpoints both return a Spotify-shaped payload, so
  // downstream handling is identical.
  const fetchAlbumBySource = (source: string, id: string, name?: string, artist?: string) => {
    const params = new URLSearchParams({
      name: name || albumName,
      artist: artist || artistName || '',
    });
    const base = source === 'itunes' ? '/api/itunes/album/' : '/api/spotify/album/';
    return fetch(`${base}${encodeURIComponent(id)}?${params}`);
  };

  let albumData: Record<string, unknown> | null = null;

  // 1) Primary: the canonical tagged source, via the SAME /api/album/<id>/tracks
  //    endpoint the Enhanced view uses for its canonical tracklist.
  if (canonical) {
    const params = new URLSearchParams({
      name: albumName,
      artist: artistName || '',
      source: canonical.source,
    });
    const response = await fetch(`/api/album/${encodeURIComponent(canonical.id)}/tracks?${params}`);
    if (response.ok) {
      const data = await response.json();
      if (data && data.success && Array.isArray(data.tracks) && data.tracks.length) {
        albumData = { ...data.album, tracks: data.tracks };
      }
    }
  }

  // 2) Fallback: the stored spotify/iTunes id, then a last-resort search.
  if (!albumData) {
    let response: Response | undefined;
    if (spotifyAlbumId) {
      response = await fetchAlbumBySource('spotify', spotifyAlbumId);
    } else if (itunesAlbumId) {
      response = await fetchAlbumBySource('itunes', itunesAlbumId);
    }

    if (!response || !response.ok) {
      const query = `${artistName || ''} ${albumName}`.trim();
      const searchResponse = await fetch('/api/enhanced-search', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ query }),
      });
      if (!searchResponse.ok)
        throw new Error(
          i18nT('artist.redownload.searchFailed', { defaultValue: 'Album search failed' }),
        );
      const searchData = await searchResponse.json();
      const spotHit = searchData.spotify_albums?.[0];
      const found = spotHit || searchData.itunes_albums?.[0];
      if (!found || !found.id) {
        window.showToast?.(
          i18nT('artist.redownload.notFound', {
            defaultValue: 'Could not find "{{album}}" by {{artist}}',
            album: albumName,
            artist:
              artistName || i18nT('artist.redownload.unknownArtist', { defaultValue: 'unknown' }),
          }),
          'warning',
        );
        return;
      }
      // Fetch from the MATCHING source endpoint — the old fallback always hit
      // Spotify, which is wrong for an iTunes search hit.
      response = await fetchAlbumBySource(
        spotHit ? 'spotify' : 'itunes',
        found.id,
        found.name,
        found.artist,
      );
    }

    if (!response.ok)
      throw new Error(
        i18nT('artist.redownload.loadFailed', {
          defaultValue: 'Failed to load album: {{status}}',
          status: response.status,
        }),
      );
    albumData = await response.json();
  }

  const tracks = (albumData?.tracks || []) as Record<string, unknown>[];
  if (!albumData || tracks.length === 0) {
    window.showToast?.(
      i18nT('artist.redownload.noTracks', {
        defaultValue: 'No tracks found for "{{album}}"',
        album: albumName,
      }),
      'warning',
    );
    return;
  }

  const resolvedId = albumData.id || spotifyAlbumId || album.id;
  const virtualPlaylistId = `library_redownload_${resolvedId}`;
  const playlistName = `[${artistName || 'Unknown'}] ${albumData.name}`;

  const enrichedTracks = tracks.map((track) => ({
    ...track,
    album: {
      name: albumData.name,
      id: albumData.id,
      album_type: albumData.album_type || 'album',
      images: albumData.images || [],
      release_date: albumData.release_date,
      total_tracks: albumData.total_tracks,
    },
  }));

  const pageState = window.artistDetailPageState as
    | { currentArtistId?: unknown; enhancedData?: { artist?: { thumb_url?: string } } }
    | undefined;
  const artistObject = {
    id: pageState?.currentArtistId || `library_${artistName || album.id}`,
    name: artistName || '',
    image_url: pageState?.enhancedData?.artist?.thumb_url || '',
  };
  const images = albumData.images as { url?: string }[] | undefined;
  const fullAlbumObject = {
    name: albumData.name,
    id: albumData.id,
    album_type: albumData.album_type || 'album',
    images: albumData.images || [],
    image_url: images?.[0]?.url || null,
    release_date: albumData.release_date,
    total_tracks: albumData.total_tracks,
    artists: albumData.artists || [{ name: artistName || '' }],
  };

  await window.openDownloadMissingModalForArtistAlbum?.(
    virtualPlaylistId,
    playlistName,
    enrichedTracks,
    fullAlbumObject,
    artistObject,
    true,
  );

  window.registerArtistDownload?.(
    artistObject,
    fullAlbumObject,
    virtualPlaylistId,
    String(fullAlbumObject.album_type || 'album'),
  );
}
