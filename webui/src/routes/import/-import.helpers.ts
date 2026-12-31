import type { TFunction } from 'i18next';

import { t as i18nT } from '@/i18n';

import type { ImportAlbumMatch, ImportQueueEntry, ImportStagingFile } from './-import.types';

export const IMPORT_PLACEHOLDER_IMAGE = '/static/placeholder.png';

/** Providers whose display name is a brand stay latin; the words below are the page's own. */
const IMPORT_SOURCE_LABELS: Record<string, { label: string; key?: string }> = {
  amazon: { label: 'Amazon Music' },
  bandcamp: { label: 'Bandcamp' },
  deezer: { label: 'Deezer' },
  discogs: { label: 'Discogs' },
  hydrabase: { label: 'Hydrabase' },
  itunes: { label: 'Apple Music' },
  jiosaavn: { label: 'JioSaavn' },
  musicbrainz: { label: 'MusicBrainz' },
  playlist: { label: 'Playlist', key: 'import.helpers.sourcePlaylist' },
  soulseek: { label: 'Basic Search', key: 'import.helpers.sourceBasicSearch' },
  spotify: { label: 'Spotify' },
  youtube_videos: { label: 'Music Videos', key: 'import.helpers.sourceMusicVideos' },
};

export function formatImportBytes(bytes: number, t: TFunction = i18nT): string {
  if (bytes > 1_073_741_824)
    return t('import.helpers.bytesGb', {
      size: (bytes / 1_073_741_824).toFixed(1),
      defaultValue: '{{size}} GB',
    });
  if (bytes > 1_048_576)
    return t('import.helpers.bytesMb', {
      size: (bytes / 1_048_576).toFixed(0),
      defaultValue: '{{size}} MB',
    });
  return t('import.helpers.bytesKb', {
    size: (bytes / 1024).toFixed(0),
    defaultValue: '{{size}} KB',
  });
}

export function getImportSourceLabel(
  source: string | null | undefined,
  t: TFunction = i18nT,
): string {
  if (!source) return '';
  const entry = IMPORT_SOURCE_LABELS[source.toLowerCase()];
  if (!entry) return source;
  return entry.key ? t(entry.key, { defaultValue: entry.label }) : entry.label;
}

/**
 * Label a fallback result row so it is obvious which provider actually returned it.
 */
export function getImportSourceBadgeText(
  resultSource: string | null | undefined,
  lookupSource: string | null | undefined,
  t: TFunction = i18nT,
): string {
  if (!resultSource || !lookupSource) return '';
  if (resultSource.toLowerCase() === lookupSource.toLowerCase()) return '';
  return t('import.helpers.viaSource', {
    source: getImportSourceLabel(resultSource, t),
    defaultValue: 'via {{source}}',
  });
}

export function getTrackDisplayInfo(match: ImportAlbumMatch, index: number, t: TFunction = i18nT) {
  const track = match.track || match.spotify_track || {};
  const rawTrackNumber = track.track_number ?? track.trackNumber ?? null;
  const trackNumber =
    rawTrackNumber === null || rawTrackNumber === undefined || rawTrackNumber === ''
      ? null
      : String(rawTrackNumber).split('/')[0]?.trim() || null;

  return {
    track,
    name:
      track.name ||
      track.title ||
      t('import.helpers.trackFallback', { number: index + 1, defaultValue: 'Track {{number}}' }),
    trackNumber,
    displayTrackNumber: trackNumber || String(index + 1),
  };
}

export function getEffectiveAlbumMatches(
  matches: ImportAlbumMatch[],
  stagingFiles: ImportStagingFile[],
  overrides: Record<number, number>,
): ImportAlbumMatch[] {
  return matches.flatMap((match, index) => {
    if (Object.hasOwn(overrides, index)) {
      const override = overrides[index];
      if (override === -1) return [];
      const stagingFile = stagingFiles[override];
      // A manual re-assignment pairs a different file: the library_status was
      // computed for the original file, so drop it rather than show a stale
      // badge. match_type described the ORIGINAL pairing's provenance — a
      // human pairing is not an exact-ID proof, so null it too (the backend
      // gate only skips on exact-ID pairings; a stale 'mbid' would let a
      // manually-paired file be wrongly skipped as "already owned").
      // The backend re-checks the actual file at process time.
      return stagingFile
        ? [
            {
              ...match,
              staging_file: stagingFile,
              confidence: 0,
              match_type: null,
              library_status: null,
            },
          ]
        : [];
    }
    return match.staging_file ? [match] : [];
  });
}

export function getDisplayedMatchFile(
  match: ImportAlbumMatch,
  index: number,
  stagingFiles: ImportStagingFile[],
  overrides: Record<number, number>,
): { file: ImportStagingFile | null; confidence: number; isOverride: boolean } {
  if (Object.hasOwn(overrides, index)) {
    const override = overrides[index];
    if (override === -1) return { file: null, confidence: match.confidence, isOverride: false };
    return {
      file: stagingFiles[override] ?? null,
      confidence: 1,
      isOverride: true,
    };
  }

  if (!match.staging_file) {
    return { file: null, confidence: match.confidence, isOverride: false };
  }

  const autoFileName = match.staging_file.filename;
  const reassigned = Object.entries(overrides).some(([trackIndex, stagingFileIndex]) => {
    const file = stagingFiles[stagingFileIndex];
    return file && file.filename === autoFileName && Number(trackIndex) !== index;
  });

  return {
    file: reassigned ? null : match.staging_file,
    confidence: match.confidence,
    isOverride: false,
  };
}

export function getUnmatchedStagingFiles(
  matches: ImportAlbumMatch[],
  stagingFiles: ImportStagingFile[],
  overrides: Record<number, number>,
): Array<{ file: ImportStagingFile; index: number }> {
  return stagingFiles.flatMap((file, index) => {
    if (Object.values(overrides).includes(index)) return [];

    const autoUsed = matches.some((match, matchIndex) => {
      if (Object.hasOwn(overrides, matchIndex)) return false;
      return match.staging_file?.filename === file.filename;
    });

    return autoUsed ? [] : [{ file, index }];
  });
}

export function getQueueProgressPercent(entry: ImportQueueEntry): number {
  if (entry.status === 'done' || entry.status === 'error') return 100;
  if (entry.total <= 0) return 0;
  return Math.round((entry.processed / entry.total) * 100);
}

export function getQueueStatusText(entry: ImportQueueEntry, t: TFunction = i18nT): string {
  if (entry.status === 'running') return `${entry.processed}/${entry.total}`;
  if (entry.status === 'done') {
    return entry.errors.length > 0
      ? t('import.helpers.queueErrors', {
          processed: entry.processed,
          total: entry.total,
          errors: entry.errors.length,
          defaultValue: '{{processed}}/{{total}} ({{errors}} err)',
        })
      : t('import.helpers.queueDone', { defaultValue: 'Done' });
  }
  return t('import.helpers.queueFailed', { defaultValue: 'Failed' });
}

export function formatDuration(durationMs: number | null | undefined): string {
  if (!durationMs) return '';
  const minutes = Math.floor(durationMs / 60_000);
  const seconds = String(Math.floor((durationMs % 60_000) / 1000)).padStart(2, '0');
  return `${minutes}:${seconds}`;
}
